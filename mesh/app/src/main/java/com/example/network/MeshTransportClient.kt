package com.example.network

import com.example.model.HistoryResponse
import com.example.model.TransportStatus
import com.example.model.WirePacket
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.io.IOException
import java.util.concurrent.TimeUnit

class MeshTransportClient(
    private val scope: CoroutineScope,
    private val onStatusChanged: (TransportStatus, String) -> Unit,
    private val onHistoryLoaded: (List<WirePacket>) -> Unit,
    private val onPacketReceived: (WirePacket) -> Unit
) {
    private val moshi: Moshi = Moshi.Builder()
        .addLast(KotlinJsonAdapterFactory())
        .build()

    private val packetAdapter = moshi.adapter(WirePacket::class.java)
    private val historyAdapter = moshi.adapter(HistoryResponse::class.java)

    private val okHttpClient = OkHttpClient.Builder()
        .followRedirects(false)
        .pingInterval(20, TimeUnit.SECONDS)
        .connectTimeout(6, TimeUnit.SECONDS)
        .callTimeout(8, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    @Volatile
    private var activeWebSocket: WebSocket? = null

    @Volatile
    private var generation = 0L

    private var connectJob: Job? = null

    @Synchronized
    fun start(hubHost: String, httpPort: Int, wsPort: Int, operatorName: String, authToken: String = "") {
        stop()
        val cleanToken = authToken.trim()
        val hosts = hubHost.split(',').mapNotNull { value ->
            val clean = value.trim()
            if (clean.isEmpty()) return@mapNotNull null
            val withScheme = when {
                clean.startsWith("wss://") -> "https://" + clean.removePrefix("wss://")
                clean.startsWith("ws://") -> "http://" + clean.removePrefix("ws://")
                "://" in clean -> clean
                else -> "http://$clean"
            }
            withScheme.toHttpUrlOrNull()?.takeIf { it.username.isEmpty() && it.password.isEmpty() }
        }.distinctBy { it.scheme to it.host }
        if (hosts.isEmpty()) {
            onStatusChanged(TransportStatus.DISCONNECTED, "Tap to connect to a room")
            return
        }
        val attemptGeneration = generation
        connectJob = scope.launch(Dispatchers.IO) {
            var backoffMs = 1500L
            var nextHost = 0
            while (isActive && generation == attemptGeneration) {
                val host = hosts[nextHost]
                nextHost = (nextHost + 1) % hosts.size
                onStatusChanged(TransportStatus.CONNECTING, "Connecting to ${host.host}:$wsPort...")
                val historyCall = fetchHistory(host, httpPort, cleanToken, attemptGeneration)
                val connected = try {
                    openSocketAndWait(host, wsPort, operatorName, cleanToken, attemptGeneration)
                } finally {
                    historyCall.cancel()
                }
                if (generation != attemptGeneration) break
                if (connected) {
                    backoffMs = 1500L
                }
                onStatusChanged(TransportStatus.CONNECTING, "Reconnecting to ${host.host}:$wsPort...")
                delay(kotlin.random.Random.nextLong(backoffMs, backoffMs + 500))
                backoffMs = (backoffMs * 2).coerceAtMost(10_000L)
            }
        }
    }

    private fun fetchHistory(host: okhttp3.HttpUrl, httpPort: Int, authToken: String, attemptGeneration: Long): Call {
        val url = host.newBuilder().port(httpPort).encodedPath("/api/messages").query(null).fragment(null).build()
        val requestBuilder = Request.Builder().url(url).get()
        if (authToken.isNotEmpty()) {
            requestBuilder.header("Authorization", "Bearer $authToken")
        }
        return okHttpClient.newCall(requestBuilder.build()).also { call ->
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = Unit

                override fun onResponse(call: Call, response: Response) {
                    response.use {
                        if (generation == attemptGeneration && it.isSuccessful) readHistory(it.body?.string().orEmpty())
                    }
                }
            })
        }
    }

    private fun readHistory(text: String) {
        runCatching { historyAdapter.fromJson(text) }.getOrNull()?.let { onHistoryLoaded(it.messages) }
    }

    private suspend fun openSocketAndWait(
        host: okhttp3.HttpUrl,
        wsPort: Int,
        operatorName: String,
        authToken: String,
        attemptGeneration: Long
    ): Boolean {
        val signal = kotlinx.coroutines.CompletableDeferred<Boolean>()
        var didOpen = false
        val wsUrl = host.newBuilder().port(wsPort).encodedPath("/ws").query(null).fragment(null).build()
        val requestBuilder = Request.Builder().url(wsUrl)
        if (authToken.isNotEmpty()) {
            requestBuilder.header("Authorization", "Bearer $authToken")
        }
        val request = requestBuilder.build()

        val ws = okHttpClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                if (generation != attemptGeneration) return
                didOpen = true
                onStatusChanged(TransportStatus.CONNECTED, "Live - ${host.host}:$wsPort")
                val presence = WirePacket(
                    type = "presence",
                    name = operatorName,
                    host = "android"
                )
                webSocket.send(packetAdapter.toJson(presence))
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (generation != attemptGeneration) return
                val packet = runCatching { packetAdapter.fromJson(text) }.getOrNull() ?: return
                if (packet.type == "history") readHistory(text) else onPacketReceived(packet)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (!signal.isCompleted) signal.complete(didOpen)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (generation == attemptGeneration) onStatusChanged(
                    TransportStatus.ERROR,
                    t.localizedMessage?.take(64) ?: "Socket connection failed"
                )
                if (!signal.isCompleted) signal.complete(didOpen)
            }
        })

        synchronized(this) {
            if (generation == attemptGeneration) activeWebSocket = ws else ws.cancel()
        }
        return try {
            signal.await()
        } finally {
            if (activeWebSocket === ws) activeWebSocket = null
            ws.cancel()
        }
    }

    fun sendPacket(packet: WirePacket): Boolean {
        val json = packetAdapter.toJson(packet)
        return activeWebSocket?.send(json) ?: false
    }

    @Synchronized
    fun stop() {
        generation++
        activeWebSocket?.cancel()
        connectJob?.cancel()
        connectJob = null
        activeWebSocket = null
    }
}
