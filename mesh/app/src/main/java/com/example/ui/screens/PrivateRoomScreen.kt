package com.example.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.example.BuildConfig
import com.example.R
import com.example.network.FleetJob
import com.example.network.FleetModel
import com.example.network.PrivateRoomAgent
import com.example.network.PrivateRoomPacket
import com.example.ui.PrivateRoomViewModel

@Composable
fun PrivateRoomScreen(viewModel: PrivateRoomViewModel, onOpenWorkspace: (() -> Unit)?) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    var target by rememberSaveable { mutableStateOf("Jarvis") }
    var draft by rememberSaveable { mutableStateOf("") }
    var showTargets by rememberSaveable { mutableStateOf(false) }
    var showFleet by rememberSaveable { mutableStateOf(false) }
    var selectedProvider by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedModel by rememberSaveable { mutableStateOf<String?>(null) }
    var image by rememberSaveable { mutableStateOf("") }
    val agent = state.agents.firstOrNull { it.name == target }
    val model = agent?.models?.firstOrNull { it.provider == selectedProvider && it.model == selectedModel }
    var showSettings by rememberSaveable { mutableStateOf(state.address.isBlank()) }
    val history = rememberLazyListState()

    DisposableEffect(viewModel) {
        viewModel.start()
        onDispose { viewModel.stop() }
    }
    LaunchedEffect(state.messages.lastOrNull()?.id) {
        if (state.messages.isNotEmpty()) history.scrollToItem(state.messages.lastIndex)
    }

    val targetAvailable = when (target) {
        "@all" -> true
        "@agents" -> state.agents.any { it.online }
        else -> state.agents.any { it.name == target && it.online }
    }

    Scaffold(contentWindowInsets = WindowInsets.safeDrawing) { insets ->
        Column(Modifier.fillMaxSize().padding(insets).imePadding().padding(horizontal = 16.dp)) {
            Row(
                Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(if (BuildConfig.PRIVATE_ROOM_ONLY) R.string.app_name_private else R.string.app_name), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
                    Text(
                        state.status,
                        style = MaterialTheme.typography.bodySmall,
                        color = if (state.connected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.testTag("private_room_status")
                    )
                }
                if (state.fleetSupported) TextButton(onClick = { showFleet = true }) { Text("Agents") }
                TextButton(onClick = { showSettings = true }) { Text("Settings") }
            }
            HorizontalDivider()

            if (state.messages.isEmpty()) {
                Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Text(
                        if (state.connected) "Choose who should reply and send a message." else "Messages appear when the room connects.",
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            } else {
                LazyColumn(
                    modifier = Modifier.weight(1f).fillMaxWidth().testTag("private_room_history"),
                    state = history,
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    items(state.messages, key = { it.id.orEmpty() }) { message ->
                        PrivateRoomBubble(message, state.operator)
                    }
                }
            }

            HorizontalDivider()
            Column(Modifier.padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Box {
                    TextButton(onClick = { showTargets = true }) { Text("To  " + targetLabel(target)) }
                    DropdownMenu(expanded = showTargets, onDismissRequest = { showTargets = false }) {
                        DropdownMenuItem(
                            text = { Text("All online agents") },
                            onClick = { target = "@agents"; selectedProvider = null; selectedModel = null; showTargets = false }
                        )
                        state.agents.forEach { agent ->
                            DropdownMenuItem(
                                text = { Text(agent.name + if (agent.online) " · Online" else " · Offline") },
                                enabled = agent.online,
                                onClick = {
                                    if (target != agent.name) {
                                        selectedProvider = null
                                        selectedModel = null
                                        image = ""
                                    }
                                    target = agent.name
                                    showTargets = false
                                }
                            )
                        }
                        DropdownMenuItem(
                            text = { Text("Room chat") },
                            onClick = { target = "@all"; selectedProvider = null; selectedModel = null; showTargets = false }
                        )
                    }
                }
                if (target == "Jarvis") LibraryVoice(state) { viewModel.send(it, "Jarvis") }
                if (state.connected && !targetAvailable) {
                    Text(
                        if (target == "@agents") "No agents are online." else "$target is offline.",
                        style = MaterialTheme.typography.bodySmall
                    )
                }
                if (agent != null && state.fleetSupported && (agent.models.isNotEmpty() || selectedModel != null)) {
                    FleetModelMenu(agent.models, model) { option ->
                        selectedProvider = option?.provider
                        selectedModel = option?.model
                        image = ""
                    }
                }
                if (model != null && "vision" in model.capabilities) {
                    OutlinedTextField(image, { if (it.length <= 256) image = it }, singleLine = true,
                        label = { Text("Image filename on ${agent?.name}") }, modifier = Modifier.fillMaxWidth())
                }
                if (state.fleetSupported && !com.example.BuildConfig.PRIVATE_ROOM_ONLY) {
                    TextButton(
                        enabled = state.connected && draft.isNotBlank() && !state.planning,
                        onClick = { viewModel.proposePlan(draft) }
                    ) { Text(if (state.planning) "Planning…" else "Plan with Jarvis") }
                }
                state.notice?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = draft,
                        onValueChange = { if (it.length <= 8_000) draft = it },
                        label = { Text("Message") },
                        minLines = 1,
                        maxLines = 4,
                        modifier = Modifier.weight(1f).testTag("private_room_draft")
                    )
                    Button(
                        enabled = state.connected && targetAvailable && draft.isNotBlank() &&
                            (selectedModel == null || (model != null && agent?.activity != "working")),
                        onClick = {
                            val sent = if (model == null) viewModel.send(draft, target) else viewModel.sendFleet(
                                listOf(FleetJob(target, model.provider, model.model, draft.trim(), image.trim().ifBlank { null }))
                            )
                            if (sent) {
                                draft = ""
                                image = ""
                            }
                        },
                        modifier = Modifier.testTag("private_room_send")
                    ) { Text("Send") }
                }
            }
        }
    }

    if (showFleet) {
        AlertDialog(
            onDismissRequest = { showFleet = false },
            title = { Text("Agents") },
            text = {
                LazyColumn(verticalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.heightIn(max = 420.dp)) {
                    items(state.agents, key = { it.name }) { FleetAgentDetails(it) }
                }
            },
            confirmButton = { TextButton(onClick = { showFleet = false }) { Text("Done") } }
        )
    }

    state.planSummary?.let { summary ->
        AlertDialog(
            onDismissRequest = viewModel::dismissPlan,
            title = { Text("Jarvis assignment") },
            text = {
                LazyColumn(verticalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.heightIn(max = 420.dp)) {
                    item { Text(summary) }
                    items(state.planJobs, key = { it.target }) { job ->
                        Column {
                            Text("${job.target} · ${job.provider} / ${job.model}", fontWeight = FontWeight.SemiBold)
                            job.image?.let { Text("Image · $it") }
                            Text(job.body)
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(
                    enabled = state.connected && state.planJobs.isNotEmpty(),
                    onClick = {
                        if (viewModel.sendFleet(state.planJobs)) {
                            draft = ""
                            viewModel.dismissPlan()
                        }
                    }
                ) { Text("Dispatch") }
            },
            dismissButton = { TextButton(onClick = viewModel::dismissPlan) { Text("Close") } }
        )
    }

    if (showSettings) {
        var address by rememberSaveable { mutableStateOf(state.address) }
        var name by rememberSaveable { mutableStateOf(state.operator) }
        var invalidAddress by rememberSaveable { mutableStateOf(false) }
        AlertDialog(
            onDismissRequest = { showSettings = false },
            title = { Text("Private room settings") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedTextField(
                        address, { address = it; invalidAddress = false },
                        label = { Text("Room address") },
                        placeholder = { Text("http://hub.example.ts.net:8123") },
                        singleLine = true,
                        isError = invalidAddress,
                        supportingText = if (invalidAddress) {
                            { Text("Enter the full http:// or https:// room address.") }
                        } else null
                    )
                    OutlinedTextField(
                        name, { if (it.length <= 24) name = it },
                        label = { Text("Your name") }, singleLine = true
                    )
                    onOpenWorkspace?.let { openWorkspace ->
                        TextButton(onClick = { showSettings = false; openWorkspace() }) {
                            Text("Open cloud workspace")
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    if (viewModel.configure(address, name)) showSettings = false else invalidAddress = true
                }) { Text("Connect") }
            },
            dismissButton = { TextButton(onClick = { showSettings = false }) { Text("Cancel") } }
        )
    }
}

@Composable
private fun FleetModelMenu(models: List<FleetModel>, selected: FleetModel?, onSelect: (FleetModel?) -> Unit) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    Box {
        TextButton(onClick = { expanded = true }) { Text(selected?.model ?: "Agent default model") }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }, modifier = Modifier.heightIn(max = 330.dp)) {
            DropdownMenuItem(text = { Text("Agent default model") }, onClick = { onSelect(null); expanded = false })
            models.forEach { model ->
                DropdownMenuItem(
                    text = { Text("${model.provider} / ${model.model}\n${model.price} · ${model.capabilities.joinToString()}") },
                    onClick = { onSelect(model); expanded = false }
                )
            }
        }
    }
}

@Composable
private fun FleetAgentDetails(agent: PrivateRoomAgent) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text("${agent.name} · ${agent.statusLabel()}", fontWeight = FontWeight.SemiBold)
        if (!agent.online) return@Column
        agent.activeModel?.let { Text("Running with · " + listOfNotNull(agent.activeProvider, it).joinToString(" / ")) }
        agent.defaultModel?.let { Text("Default · " + listOfNotNull(agent.defaultProvider, it).joinToString(" / ")) }
        agent.lastModel?.let { Text("Last reported · " + listOfNotNull(agent.lastProvider, it).joinToString(" / ")) }
        if (agent.models.isEmpty()) Text("No provider catalog reported.")
        agent.models.groupBy { it.provider }.forEach { (provider, models) ->
            val free = models.count { it.price == "free" }
            val local = models.count { it.price == "local" }
            Text("$provider · ${models.size} available · $free free · $local local")
        }
    }
}

@Composable
private fun PrivateRoomBubble(message: PrivateRoomPacket, operator: String) {
    val isOwn = message.replyTo == null && message.sender == operator
    Column(Modifier.fillMaxWidth(), horizontalAlignment = if (isOwn) Alignment.End else Alignment.Start) {
        Surface(
            shape = MaterialTheme.shapes.medium,
            color = if (isOwn) MaterialTheme.colorScheme.secondaryContainer else MaterialTheme.colorScheme.surfaceVariant
        ) {
            Column(Modifier.padding(horizontal = 12.dp, vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                val label = if (message.replyTo != null) message.sender + " · Reply"
                    else message.sender + " → " + targetLabel(message.target.orEmpty())
                Text(label, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
                Text(message.body.orEmpty(), style = MaterialTheme.typography.bodyLarge)
                if (message.delivery.isNotEmpty()) {
                    Text(
                        message.delivery.entries.joinToString("\n") { (agent, status) -> "$agent · " + deliveryLabel(status) },
                        style = MaterialTheme.typography.labelSmall
                    )
                }
            }
        }
    }
}

private fun targetLabel(target: String): String = when (target) {
    "@agents" -> "All online agents"
    "@all", "@room", "" -> "Room chat"
    else -> target
}

private fun deliveryLabel(status: String): String = when (status) {
    "waiting" -> "Waiting for reply"
    "replied" -> "Replied"
    "offline" -> "Offline"
    "interrupted" -> "Disconnected before reply"
    "failed" -> "Could not reply"
    else -> status
}
