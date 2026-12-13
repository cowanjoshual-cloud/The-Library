package com.example.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.example.BuildConfig
import com.example.ai.JarvisOrchestrator
import com.example.network.FleetJob
import kotlinx.coroutines.CancellationException
import com.example.network.PrivateRoomAgent
import com.example.network.PrivateRoomEvent
import com.example.network.PrivateRoomPacket
import com.example.network.PrivateRoomTransport
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.WebSocket

data class PrivateRoomState(
    val appearance: Map<String, String> = emptyMap(),
    val address: String,
    val operator: String,
    val connected: Boolean = false,
    val status: String = "Connecting…",
    val agents: List<PrivateRoomAgent> = emptyList(),
    val messages: List<PrivateRoomPacket> = emptyList(),
    val notice: String? = null,
    val fleetSupported: Boolean = false,
    val planning: Boolean = false,
    val planSummary: String? = null,
    val planJobs: List<FleetJob> = emptyList()
)

class PrivateRoomViewModel(app: Application) : AndroidViewModel(app) {
    private val preferences = app.getSharedPreferences("private_mesh_room", 0)
    private val transport = PrivateRoomTransport()
    private val jarvis by lazy { JarvisOrchestrator() }
    private var planner: Job? = null
    private val _state = MutableStateFlow(PrivateRoomState(
        address = preferences.getString("address", BuildConfig.PRIVATE_MESH_ROOM_URL).orEmpty(),
        operator = preferences.getString("operator", "Josh").orEmpty().ifBlank { "Josh" }
    ))
    val state = _state.asStateFlow()
    private var session: Job? = null
    private var socket: WebSocket? = null

    fun configure(address: String, operator: String): Boolean {
        val trimmedAddress = address.trim()
        if (PrivateRoomTransport.endpoint(trimmedAddress) == null) return false
        val name = operator.trim().take(24).ifBlank { "Josh" }
        preferences.edit().putString("address", trimmedAddress).putString("operator", name).apply()
        stop()
        _state.value = PrivateRoomState(address = trimmedAddress, operator = name)
        start()
        return true
    }

    fun start() {
        if (session?.isActive == true) return
        val endpoint = PrivateRoomTransport.endpoint(_state.value.address)
        if (endpoint == null) {
            _state.update { it.copy(status = "Set your room address to connect") }
            return
        }
        session = viewModelScope.launch {
            var delayMs = 1_000L
            while (isActive) {
                var responseCode: Int? = null
                transport.events(endpoint).collect { event ->
                    when (event) {
                        is PrivateRoomEvent.Open -> socket = event.socket
                        is PrivateRoomEvent.Packet -> {
                            if (event.packet.type == "room_snapshot") delayMs = 1_000L
                            applyPacket(event.packet)
                        }
                        is PrivateRoomEvent.End -> responseCode = event.status
                    }
                }
                socket = null
                val label = if (responseCode == 403) {
                    "Access denied. Check the Tailscale account on this phone."
                } else {
                    "Reconnecting… Make sure Tailscale is connected."
                }
                _state.update { it.copy(connected = false, agents = it.agents.map { a -> a.copy(online = false) }, status = label,
                    planSummary = null, planJobs = emptyList()) }
                delay(delayMs)
                delayMs = (delayMs * 2).coerceAtMost(10_000L)
            }
        }
    }

    fun stop() {
        planner?.cancel()
        planner = null
        session?.cancel()
        session = null
        socket = null
        _state.update { it.copy(connected = false, agents = it.agents.map { a -> a.copy(online = false) }) }
    }

    fun send(raw: String, target: String): Boolean {
        val text = raw.trim()
        val current = _state.value
        val connection = socket ?: return false
        if (!current.connected || text.isEmpty() || text.length > 8_000) return false
        if (target == "@agents" && current.agents.none { it.online }) return false
        if (target != "@all" && target != "@agents" && current.agents.none { it.name == target && it.online }) return false
        return transport.send(connection, current.operator, target, text).also { sent ->
            if (sent) _state.update { it.copy(notice = null) }
        }
    }

    fun proposePlan(raw: String) {
        val request = raw.trim()
        val current = _state.value
        if (!current.connected || !current.fleetSupported || request.isEmpty() || planner?.isActive == true) return
        planner = viewModelScope.launch {
            _state.update { it.copy(planning = true, planSummary = null, planJobs = emptyList(), notice = null) }
            try {
                val plan = jarvis.proposeFleetPlan(request, current.agents)
                _state.update { it.copy(planSummary = plan.summary, planJobs = plan.jobs) }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                _state.update { it.copy(notice = "Jarvis couldn't plan the assignment. Check the Gemini connection.") }
            } finally {
                _state.update { it.copy(planning = false) }
            }
        }
    }

    fun dismissPlan() {
        _state.update { it.copy(planSummary = null, planJobs = emptyList()) }
    }

    fun sendFleet(jobs: List<FleetJob>): Boolean {
        val current = _state.value
        val connection = socket ?: return false
        if (!current.connected || !current.fleetSupported || jobs.isEmpty()) return false
        val valid = jobs.all { job ->
            current.agents.any { agent ->
                agent.name == job.target && agent.online && agent.activity != "working" &&
                    agent.models.any { it.provider == job.provider && it.model == job.model }
            }
        }
        if (!valid) {
            _state.update { it.copy(notice = "A selected agent or model is no longer available.") }
            return false
        }
        return transport.sendFleet(connection, current.operator, jobs)
    }

    private fun applyPacket(packet: PrivateRoomPacket) {
        _state.update { it.withPacket(packet) }
    }
}

internal fun PrivateRoomState.withPacket(packet: PrivateRoomPacket): PrivateRoomState =
    when (packet.type) {
        "room_appearance" -> copy(appearance = packet.appearance)
        "room_snapshot" -> copy(
            appearance = packet.appearance,
            connected = true, status = "Connected", agents = packet.participants, fleetSupported = packet.fleetSupported,
            messages = packet.messages.filter { it.id != null && it.sender != null && it.body != null }.takeLast(200)
        )
        "room_roster" -> copy(agents = packet.participants, fleetSupported = packet.fleetSupported)
        "room_error" -> copy(notice = packet.body)
        "room_delivery" -> {
            val agent = packet.agent
            val status = packet.status
            if (agent == null || status == null) this else copy(messages = messages.map { message ->
                if (message.id == packet.id) message.copy(delivery = message.delivery + (agent to status)) else message
            })
        }
        else -> {
            if (packet.id == null || packet.sender == null || packet.body == null || messages.any { it.id == packet.id }) {
                this
            } else {
                copy(messages = (messages + packet).takeLast(200))
            }
        }
    }
