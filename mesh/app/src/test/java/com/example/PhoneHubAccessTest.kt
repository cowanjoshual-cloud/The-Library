package com.example

import com.example.model.TransportStatus
import com.example.network.PhoneHubServer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PhoneHubAccessTest {
    @Test
    fun hostingRequiresTailnetAddressAndStrongCredential() {
        val statuses = mutableListOf<Pair<TransportStatus, String>>()
        val hub = PhoneHubServer(
            scope = CoroutineScope(Dispatchers.Unconfined),
            historyProvider = { emptyList() },
            onStatusChanged = { status, message -> statuses.add(status to message) },
            onClientCountChanged = {},
            onPacketReceived = {}
        )

        hub.start(8123, 8124, "192.168.1.10", "a".repeat(32))
        assertEquals(TransportStatus.ERROR, statuses.last().first)
        assertTrue(statuses.last().second.contains("Tailscale IPv4"))

        hub.start(8123, 8124, "100.64.1.2", "")
        assertEquals(TransportStatus.ERROR, statuses.last().first)
        assertTrue(statuses.last().second.contains("access token"))
    }
}
