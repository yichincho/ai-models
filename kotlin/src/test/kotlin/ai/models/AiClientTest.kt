package ai.models

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File

class AiClientTest {
    private val server = MockWebServer()

    @Before fun start() = server.start()
    @After fun stop() = server.shutdown()

    private fun spec(format: ApiFormat, name: String = "NVIDIA") = ProviderSpec(
        name = name, label = name, format = format,
        baseUrl = server.url(if (format == ApiFormat.OPENAI) "/v1" else "").toString().trimEnd('/'),
        keyEnv = "K", recommended = "b",
        models = listOf(ModelEntry("a", status = "fail"), ModelEntry("b", status = "ok"), ModelEntry("c")),
    )

    @Test fun openAiChatStripsThinkingAndSendsKey() {
        server.enqueue(MockResponse().setBody("""{"choices":[{"message":{"content":"<think>hmm {x}</think> {\"ok\":1}"}}]}"""))
        val reply = AiClient(spec(ApiFormat.OPENAI), "secret").chat("b", "sys", "hi", json = true)
        assertEquals("""{"ok":1}""", reply)
        val req = server.takeRequest()
        assertEquals("/v1/chat/completions", req.path)
        assertEquals("Bearer secret", req.getHeader("Authorization"))
        assertFalse(JSONObject(req.body.readUtf8()).has("response_format")) // only DeepSeek gets it
    }

    @Test fun deepSeekJsonModeIsForced() {
        server.enqueue(MockResponse().setBody("""{"choices":[{"message":{"content":"{}"}}]}"""))
        AiClient(spec(ApiFormat.OPENAI, "DEEPSEEK"), "k").chat("m", "sys", "hi", json = true)
        assertTrue(JSONObject(server.takeRequest().body.readUtf8()).has("response_format"))
    }

    @Test fun geminiChatSkipsThoughtParts() {
        server.enqueue(MockResponse().setBody(
            """{"candidates":[{"content":{"parts":[{"text":"plan","thought":true},{"text":"answer"}]}}]}"""))
        assertEquals("answer", AiClient(spec(ApiFormat.GEMINI, "GEMINI"), "g").chat("gemini-x", "sys", "hi"))
        val req = server.takeRequest()
        assertEquals("/v1beta/models/gemini-x:generateContent", req.path)
        assertEquals("g", req.getHeader("x-goog-api-key"))
    }

    @Test fun probeReturnsReadableReason() {
        server.enqueue(MockResponse().setResponseCode(404).setBody("""{"detail":"Function not found"}"""))
        val reason = AiClient(spec(ApiFormat.OPENAI), "k").probe("gone")!!
        assertTrue(reason, "404" in reason && "下架" in reason && "Function not found" in reason)
        server.enqueue(MockResponse().setBody("""{"choices":[{"message":{"content":"OK"}}]}"""))
        assertNull(AiClient(spec(ApiFormat.OPENAI), "k").probe("good"))
    }

    @Test fun listModelsBothFormats() {
        server.enqueue(MockResponse().setBody("""{"data":[{"id":"z"},{"id":"a"}]}"""))
        assertEquals(listOf("a", "z"), AiClient(spec(ApiFormat.OPENAI), "k").listModels())
        server.enqueue(MockResponse().setBody(
            """{"models":[{"name":"models/g1","supportedGenerationMethods":["generateContent"]},{"name":"models/emb","supportedGenerationMethods":["embedContent"]}]}"""))
        assertEquals(listOf("g1"), AiClient(spec(ApiFormat.GEMINI, "GEMINI"), "k").listModels())
    }

    @Test fun suggestionSkipsFailedAndFollowsCatalogOrder() {
        val s = spec(ApiFormat.OPENAI)
        assertEquals("keep", suggestModel(s, listOf("keep", "b"), "keep"))
        assertEquals("b", suggestModel(s, listOf("a", "b", "c"), "gone"))
        assertEquals("gone", suggestModel(s, emptyList(), "gone"))
    }

    @Test fun choicesPutWorkingModelsFirstAndDropFailed() {
        assertEquals(listOf("b", "c"), spec(ApiFormat.OPENAI).choices())
    }

    @Test fun catalogParsesTheRealFileAndFallsBack() {
        val real = File("../models.json").readText()
        val catalog = Catalog.parse(real)
        assertEquals(setOf("GEMINI", "NVIDIA", "DEEPSEEK"), catalog.providers.keys)
        assertEquals(ApiFormat.GEMINI, catalog["GEMINI"]!!.format)
        assertTrue(catalog["NVIDIA"]!!.models.isNotEmpty())

        server.enqueue(MockResponse().setResponseCode(500))
        val cache = File.createTempFile("models", ".json").also { it.delete() }
        val loaded = Catalog.load(cache, bundled = real, url = server.url("/models.json").toString())
        assertEquals(catalog, loaded)
        assertFalse(cache.exists())

        server.enqueue(MockResponse().setBody(real.replace("\"updatedAt\": \"", "\"updatedAt\": \"fresh-")))
        assertTrue(Catalog.load(cache, real, server.url("/models.json").toString()).updatedAt.startsWith("fresh-"))
        assertTrue(cache.exists())
    }
}
