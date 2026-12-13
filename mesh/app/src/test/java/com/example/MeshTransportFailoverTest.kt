package com.example

import com.example.model.TransportStatus
import com.example.network.MeshTransportClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import org.java_websocket.WebSocket
import org.java_websocket.handshake.ClientHandshake
import org.java_websocket.server.WebSocketServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetSocketAddress
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

class MeshTransportFailoverTest {
    private class Room(address: String, port: Int, private val history: String) :
        WebSocketServer(InetSocketAddress(address, port)) {
        private val ready = CountDownLatch(1)

        override fun onStart() { ready.countDown() }
        override fun onError(conn: WebSocket?, ex: Exception) = Unit
        override fun onClose(conn: WebSocket, code: Int, reason: String, remote: Boolean) = Unit
        override fun onMessage(conn: WebSocket, message: String) = Unit
        override fun onOpen(conn: WebSocket, handshake: ClientHandshake) {
            conn.send("""{"type":"history","messages":[{"body":"$history","sender":"operator","target":"@all"}]}""")
        }

        fun awaitStart() {
            start()
            assertTrue("Room did not bind", ready.await(5, TimeUnit.SECONDS))
        }
    }

    @Test
    fun readsHistoryThroughWebSocketAndReconnectsToSurvivingHost() {
        val primary = Room("127.0.0.1", 0, "primary")
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        val connections = LinkedBlockingQueue<String>()
        val history = LinkedBlockingQueue<String>()
        val client = MeshTransportClient(
            scope,
            onStatusChanged = { status, detail ->
                if (status == TransportStatus.CONNECTED) connections.offer(detail)
            },
            onHistoryLoaded = { packets -> packets.firstOrNull()?.body?.let(history::offer) },
            onPacketReceived = {}
        )
        primary.awaitStart()
        val backup = Room("127.0.0.2", primary.port, "backup")
        try {
            backup.awaitStart()
            client.start("127.0.0.1,127.0.0.2", primary.port, primary.port, "operator")
            assertTrue(connections.poll(10, TimeUnit.SECONDS)?.contains("127.0.0.1") == true)
            assertEquals("primary", history.poll(10, TimeUnit.SECONDS))

            primary.stop(100)
            assertTrue(connections.poll(10, TimeUnit.SECONDS)?.contains("127.0.0.2") == true)
            assertEquals("backup", history.poll(10, TimeUnit.SECONDS))
        } finally {
            client.stop()
            scope.cancel()
            backup.stop(100)
            primary.stop(100)
        }
    }
}
