package com.example.ui.screens

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Bolt
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.Forum
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import com.example.R
import com.example.data.cloud.DynamicWidgetCloud
import com.example.data.cloud.MeshMessageCloud
import com.example.data.cloud.MeshThreadCloud
import com.example.data.local.AgentSlotEntity
import com.example.model.AgentRuntimeState
import com.example.model.MessageType
import com.example.model.ThreadMode
import com.example.ui.DEFAULT_ALL_HANDS_THREAD_ID
import com.example.ui.DEFAULT_JARVIS_THREAD_ID
import com.example.ui.MeshUiState
import com.example.ui.components.AnimatedStatusDot
import com.example.ui.components.DynamicWidgetsSheet
import com.example.ui.components.JarvisActiveStatusBanner
import com.example.ui.theme.JetBrainsMonoFamily
import com.example.ui.theme.LocalTokyoTokens
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

private fun friendlyThreadTitle(thread: MeshThreadCloud?): String {
    if (thread == null) return "All Computers"
    return when {
        thread.id == DEFAULT_ALL_HANDS_THREAD_ID &&
            thread.title.equals("All Hands on Deck", ignoreCase = true) -> "All Computers"
        thread.id == DEFAULT_JARVIS_THREAD_ID &&
            thread.title.equals("Jarvis Command", ignoreCase = true) -> "Jarvis"
        else -> thread.title
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun RoomScreen(
    state: MeshUiState,
    onSelectThread: (String) -> Unit,
    onToggleTarget: (String) -> Unit,
    onCreateConversation: (title: String, mode: ThreadMode, participants: List<String>, turns: Int, starterPrompt: String) -> Unit,
    onToggleThreadPaused: (String) -> Unit,
    onDeleteThread: (String) -> Unit,
    onSendMessage: (String) -> Boolean,
    onStartVoiceCommand: () -> Unit,
    onStopVoiceCommand: () -> Unit,
    onStopSpeaking: () -> Unit,
    onRescanDiscovery: () -> Unit,
    onRunWidget: (DynamicWidgetCloud) -> Unit,
    onOpenSettings: () -> Unit,
    onShowToast: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    val tokens = LocalTokyoTokens.current
    val context = LocalContext.current
    val isImeVisible = WindowInsets.isImeVisible

    var draft by rememberSaveable { mutableStateOf("") }
    var showChatPickerSheet by remember { mutableStateOf(false) }
    var showNewThreadDialog by remember { mutableStateOf(false) }
    var showWidgetsSheet by remember { mutableStateOf(false) }

    val listState = rememberLazyListState()

    val micPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) onStartVoiceCommand()
        else onShowToast("Microphone permission is needed for voice")
    }

    LaunchedEffect(state.activeThreadMessages.size, state.activeThreadId, isImeVisible) {
        if (state.activeThreadMessages.isNotEmpty()) {
            listState.animateScrollToItem(state.activeThreadMessages.size - 1)
        }
    }

    val configuredAgents = remember(state.agentSlots) {
        state.agentSlots.filter { it.isConfigured && it.nickname.isNotBlank() }
    }
    val threadList = remember(state.threads) {
        state.threads.ifEmpty {
            listOf(
                MeshThreadCloud(id = DEFAULT_ALL_HANDS_THREAD_ID, title = "All Computers", mode = ThreadMode.ALL_HANDS.name),
                MeshThreadCloud(id = DEFAULT_JARVIS_THREAD_ID, title = "Jarvis", mode = ThreadMode.JARVIS.name)
            )
        }
    }
    val activeThread = state.activeThread ?: threadList.firstOrNull { it.id == state.activeThreadId }
    val isJarvisMode = activeThread?.resolvedMode() == ThreadMode.JARVIS

    Column(modifier = modifier.fillMaxSize()) {
        // ONE clean, familiar chat header bar (Title ▾ on left, + and Settings on right)
        Surface(
            color = MaterialTheme.colorScheme.surface,
            modifier = Modifier.fillMaxWidth()
        ) {
            Column {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = 12.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(4.dp),
                        modifier = Modifier
                            .weight(1f, fill = false)
                            .minimumInteractiveComponentSize()
                            .clip(RoundedCornerShape(10.dp))
                            .clickable { showChatPickerSheet = true }
                            .padding(horizontal = 6.dp, vertical = 6.dp)
                            .testTag("thread_switcher_button")
                    ) {
                        Column(modifier = Modifier.weight(1f, fill = false)) {
                            Text(
                                text = friendlyThreadTitle(activeThread),
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold,
                                color = MaterialTheme.colorScheme.onSurface,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                            if (!isJarvisMode && state.selectedTargets.isNotEmpty()) {
                                Text(
                                    text = "To: ${state.selectedTargets.joinToString(", ")}",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.primary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                        Icon(
                            imageVector = Icons.Filled.KeyboardArrowDown,
                            contentDescription = "Switch chat or computers",
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(20.dp)
                        )
                    }

                    Row(verticalAlignment = Alignment.CenterVertically) {
                        if (state.widgets.isNotEmpty()) {
                            IconButton(
                                onClick = { showWidgetsSheet = true },
                                modifier = Modifier.testTag("widgets_menu_button")
                            ) {
                                Icon(
                                    imageVector = Icons.Filled.Bolt,
                                    contentDescription = "Quick actions",
                                    tint = MaterialTheme.colorScheme.secondary
                                )
                            }
                        }

                        IconButton(
                            onClick = { showNewThreadDialog = true },
                            modifier = Modifier.testTag("new_context_button")
                        ) {
                            Icon(
                                imageVector = Icons.Filled.Add,
                                contentDescription = stringResource(R.string.action_new_chat),
                                tint = MaterialTheme.colorScheme.onSurface
                            )
                        }

                        IconButton(
                            onClick = onOpenSettings,
                            modifier = Modifier.testTag("open_settings_button")
                        ) {
                            Icon(
                                imageVector = Icons.Outlined.Settings,
                                contentDescription = "Settings",
                                tint = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    }
                }
                HorizontalDivider(thickness = 1.dp, color = tokens.border)
            }
        }

        // Only visible while Jarvis is actively listening/speaking/thinking (0dp when idle)
        JarvisActiveStatusBanner(
            isListening = state.jarvisListening,
            isSpeaking = state.jarvisSpeaking,
            isThinking = state.jarvisThinking,
            partialTranscript = state.partialVoiceTranscript,
            onStopListening = onStopVoiceCommand,
            onStopSpeaking = onStopSpeaking
        )

        // Slim control bar only inside an autonomous computer-to-computer chat
        if (activeThread != null && activeThread.resolvedMode() == ThreadMode.AGENT_DM) {
            Surface(
                color = tokens.working.copy(alpha = 0.10f),
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = 14.dp, end = 4.dp, top = 2.dp, bottom = 2.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text(
                        text = "${activeThread.participants.joinToString(" ↔ ")} · ${activeThread.autoRelayTurns} turns left",
                        style = MaterialTheme.typography.labelSmall,
                        color = tokens.working,
                        modifier = Modifier.weight(1f),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    IconButton(
                        onClick = { onToggleThreadPaused(activeThread.id) },
                        modifier = Modifier.testTag("toggle_dm_pause_button")
                    ) {
                        Icon(
                            imageVector = if (activeThread.paused) Icons.Filled.PlayArrow else Icons.Filled.Pause,
                            contentDescription = if (activeThread.paused) "Resume chat" else "Pause chat",
                            tint = tokens.working,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                }
            }
        }

        // Main Chat Area
        if (state.activeThreadMessages.isEmpty()) {
            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .padding(24.dp),
                contentAlignment = Alignment.Center
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier.widthIn(max = 300.dp)
                ) {
                    Icon(
                        imageVector = Icons.Filled.Forum,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.primary.copy(alpha = 0.55f),
                        modifier = Modifier.size(36.dp)
                    )
                    Spacer(modifier = Modifier.height(10.dp))
                    Text(
                        text = stringResource(R.string.room_empty_title),
                        style = MaterialTheme.typography.titleMedium,
                        textAlign = TextAlign.Center
                    )
                    Spacer(modifier = Modifier.height(6.dp))
                    Text(
                        text = stringResource(R.string.room_empty_subtitle),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        textAlign = TextAlign.Center
                    )
                }
            }
        } else {
            LazyColumn(
                state = listState,
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth(),
                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(tokens.itemSpacingDp)
            ) {
                items(
                    state.activeThreadMessages,
                    key = { it.id.ifBlank { "${it.timestampMs}_${it.sender}" } }
                ) { msg ->
                    val slotColor = when (msg.messageType) {
                        MessageType.JARVIS.name -> MaterialTheme.colorScheme.secondary
                        MessageType.AGENT_DM.name -> tokens.working
                        else -> state.agentSlots
                            .firstOrNull { it.nickname.equals(msg.sender, ignoreCase = true) }
                            ?.let { tokens.agentPalette[it.colorIndex % tokens.agentPalette.size] }
                            ?: if (msg.fromMe) tokens.online else MaterialTheme.colorScheme.primary
                    }

                    CloudChatBubble(
                        message = msg,
                        operatorName = state.settings.operatorName,
                        senderColor = slotColor,
                        onCopy = {
                            val cb = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                            cb.setPrimaryClip(ClipData.newPlainText("Message", msg.body))
                            onShowToast("Copied")
                        }
                    )
                }
            }
        }

        // Message Composer
        val targetDisplay = when {
            isJarvisMode -> "Jarvis"
            state.selectedTargets.isNotEmpty() -> state.selectedTargets.joinToString(", ")
            else -> "everyone"
        }

        Surface(
            color = MaterialTheme.colorScheme.surface,
            modifier = Modifier.fillMaxWidth()
        ) {
            Column {
                HorizontalDivider(thickness = 1.dp, color = tokens.border)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.Bottom,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Surface(
                        color = tokens.consoleSurface,
                        shape = RoundedCornerShape(24.dp),
                        modifier = Modifier
                            .weight(1f)
                            .border(
                                1.dp,
                                if (draft.isNotBlank()) MaterialTheme.colorScheme.primary.copy(alpha = 0.5f) else tokens.border,
                                RoundedCornerShape(24.dp)
                            )
                    ) {
                        Row(
                            verticalAlignment = Alignment.Bottom,
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            IconButton(
                                onClick = {
                                    if (state.jarvisListening) {
                                        onStopVoiceCommand()
                                    } else {
                                        val granted = ContextCompat.checkSelfPermission(
                                            context,
                                            Manifest.permission.RECORD_AUDIO
                                        ) == PackageManager.PERMISSION_GRANTED
                                        if (granted) onStartVoiceCommand()
                                        else micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                    }
                                },
                                modifier = Modifier
                                    .padding(start = 2.dp, bottom = 2.dp)
                                    .testTag("composer_mic_button")
                            ) {
                                Icon(
                                    imageVector = Icons.Filled.Mic,
                                    contentDescription = stringResource(R.string.action_jarvis_voice),
                                    tint = if (state.jarvisListening) tokens.online else MaterialTheme.colorScheme.onSurfaceVariant
                                )
                            }

                            TextField(
                                value = draft,
                                onValueChange = { draft = it },
                                placeholder = {
                                    Text(
                                        text = stringResource(R.string.composer_placeholder, targetDisplay),
                                        style = MaterialTheme.typography.bodyLarge,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                },
                                textStyle = MaterialTheme.typography.bodyLarge.copy(
                                    color = MaterialTheme.colorScheme.onSurface
                                ),
                                minLines = 1,
                                maxLines = 5,
                                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                                keyboardActions = KeyboardActions(
                                    onSend = {
                                        if (draft.isNotBlank()) {
                                            onSendMessage(draft)
                                            draft = ""
                                        }
                                    }
                                ),
                                colors = TextFieldDefaults.colors(
                                    focusedContainerColor = Color.Transparent,
                                    unfocusedContainerColor = Color.Transparent,
                                    disabledContainerColor = Color.Transparent,
                                    focusedIndicatorColor = Color.Transparent,
                                    unfocusedIndicatorColor = Color.Transparent,
                                    disabledIndicatorColor = Color.Transparent,
                                    cursorColor = MaterialTheme.colorScheme.primary
                                ),
                                modifier = Modifier
                                    .weight(1f)
                                    .testTag("message_input")
                            )
                        }
                    }

                    FilledIconButton(
                        onClick = {
                            if (draft.isNotBlank()) {
                                onSendMessage(draft)
                                draft = ""
                            }
                        },
                        enabled = draft.isNotBlank(),
                        colors = IconButtonDefaults.filledIconButtonColors(
                            containerColor = MaterialTheme.colorScheme.primary,
                            contentColor = MaterialTheme.colorScheme.onPrimary,
                            disabledContainerColor = tokens.consoleSurface,
                            disabledContentColor = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f)
                        ),
                        modifier = Modifier
                            .size(48.dp)
                            .testTag("send_message_button")
                    ) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Filled.Send,
                            contentDescription = stringResource(R.string.action_send),
                            modifier = Modifier.size(20.dp)
                        )
                    }
                }
            }
        }
    }

    if (showChatPickerSheet) {
        ChatAndRecipientsSheet(
            threads = threadList,
            activeThreadId = state.activeThreadId,
            isJarvisMode = isJarvisMode,
            configuredAgents = configuredAgents,
            runtimeStates = state.runtimeStates,
            selectedTargets = state.selectedTargets,
            onSelectThread = { id ->
                onSelectThread(id)
                showChatPickerSheet = false
            },
            onToggleTarget = onToggleTarget,
            onTogglePaused = onToggleThreadPaused,
            onDeleteThread = onDeleteThread,
            onCreateNew = {
                showChatPickerSheet = false
                showNewThreadDialog = true
            },
            onDismiss = { showChatPickerSheet = false }
        )
    }

    if (showWidgetsSheet) {
        DynamicWidgetsSheet(
            widgets = state.widgets,
            onRunWidget = onRunWidget,
            onDismiss = { showWidgetsSheet = false }
        )
    }

    if (showNewThreadDialog) {
        NewConversationDialog(
            availableAgents = configuredAgents.map { it.nickname },
            onDismiss = { showNewThreadDialog = false },
            onCreate = { title, mode, participants, turns, prompt ->
                onCreateConversation(title, mode, participants, turns, prompt)
                showNewThreadDialog = false
            }
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ChatAndRecipientsSheet(
    threads: List<MeshThreadCloud>,
    activeThreadId: String,
    isJarvisMode: Boolean,
    configuredAgents: List<AgentSlotEntity>,
    runtimeStates: Map<Int, AgentRuntimeState>,
    selectedTargets: Set<String>,
    onSelectThread: (String) -> Unit,
    onToggleTarget: (String) -> Unit,
    onTogglePaused: (String) -> Unit,
    onDeleteThread: (String) -> Unit,
    onCreateNew: () -> Unit,
    onDismiss: () -> Unit
) {
    val tokens = LocalTokyoTokens.current
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "Chats",
                    style = MaterialTheme.typography.titleLarge
                )
                Button(onClick = onCreateNew) {
                    Icon(Icons.Filled.Add, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("New Chat")
                }
            }

            threads.forEach { thread ->
                val selected = thread.id == activeThreadId
                val isDm = thread.resolvedMode() == ThreadMode.AGENT_DM
                val isDefault = thread.id == DEFAULT_ALL_HANDS_THREAD_ID || thread.id == DEFAULT_JARVIS_THREAD_ID

                Surface(
                    color = if (selected) MaterialTheme.colorScheme.primary.copy(alpha = 0.14f) else tokens.consoleSurface,
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .border(
                            1.dp,
                            if (selected) MaterialTheme.colorScheme.primary else tokens.border,
                            RoundedCornerShape(12.dp)
                        )
                        .clip(RoundedCornerShape(12.dp))
                        .clickable { onSelectThread(thread.id) }
                        .testTag("thread_pill_${thread.id}")
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = friendlyThreadTitle(thread),
                                style = MaterialTheme.typography.titleSmall,
                                color = MaterialTheme.colorScheme.onSurface,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                            val sub = when {
                                isDm -> "Computer DM · ${thread.participants.joinToString(" ↔ ")}"
                                thread.resolvedMode() == ThreadMode.JARVIS -> "Talk directly with Jarvis AI"
                                thread.participants.isNotEmpty() -> thread.participants.joinToString(", ")
                                else -> "Send to all connected computers"
                            }
                            Text(
                                text = sub,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }

                        if (isDm) {
                            IconButton(onClick = { onTogglePaused(thread.id) }) {
                                Icon(
                                    imageVector = if (thread.paused) Icons.Filled.PlayArrow else Icons.Filled.Pause,
                                    contentDescription = if (thread.paused) "Resume" else "Pause",
                                    tint = tokens.working
                                )
                            }
                        }

                        if (!isDefault) {
                            IconButton(onClick = { onDeleteThread(thread.id) }) {
                                Icon(
                                    imageVector = Icons.Filled.DeleteOutline,
                                    contentDescription = "Delete chat",
                                    tint = tokens.offline
                                )
                            }
                        } else if (selected) {
                            Icon(
                                imageVector = Icons.Filled.Check,
                                contentDescription = "Active",
                                tint = MaterialTheme.colorScheme.primary
                            )
                        }
                    }
                }
            }

            if (!isJarvisMode && configuredAgents.isNotEmpty()) {
                HorizontalDivider(color = tokens.border)
                Text(
                    text = "Reply Filter",
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )

                val allSelected = selectedTargets.isEmpty()
                Surface(
                    color = if (allSelected) MaterialTheme.colorScheme.primary.copy(alpha = 0.14f) else tokens.consoleSurface,
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .border(
                            1.dp,
                            if (allSelected) MaterialTheme.colorScheme.primary else tokens.border,
                            RoundedCornerShape(12.dp)
                        )
                        .clip(RoundedCornerShape(12.dp))
                        .clickable { onToggleTarget("@all") }
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text("Everyone", style = MaterialTheme.typography.bodyMedium)
                        if (allSelected) {
                            Icon(
                                imageVector = Icons.Filled.Check,
                                contentDescription = "Selected",
                                tint = MaterialTheme.colorScheme.primary
                            )
                        }
                    }
                }

                configuredAgents.forEach { slot ->
                    val runtime = runtimeStates[slot.slotIndex]
                    val isSelected = selectedTargets.any { it.equals(slot.nickname, ignoreCase = true) }
                    val dotColor = when {
                        runtime?.isWorking == true -> tokens.working
                        runtime?.isOnline == true -> tokens.online
                        else -> MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f)
                    }
                    Surface(
                        color = if (isSelected) MaterialTheme.colorScheme.primary.copy(alpha = 0.14f) else tokens.consoleSurface,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .border(
                                1.dp,
                                if (isSelected) MaterialTheme.colorScheme.primary else tokens.border,
                                RoundedCornerShape(12.dp)
                            )
                            .clip(RoundedCornerShape(12.dp))
                            .clickable { onToggleTarget(slot.nickname) }
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 14.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            AnimatedStatusDot(color = dotColor, pulsing = runtime?.isWorking == true)
                            Text(
                                text = slot.nickname,
                                style = MaterialTheme.typography.bodyMedium,
                                modifier = Modifier.weight(1f)
                            )
                            if (isSelected) {
                                Icon(
                                    imageVector = Icons.Filled.Check,
                                    contentDescription = "Selected",
                                    tint = MaterialTheme.colorScheme.primary
                                )
                            }
                        }
                    }
                }
            }

            Spacer(modifier = Modifier.height(16.dp))
        }
    }
}

@Composable
private fun NewConversationDialog(
    availableAgents: List<String>,
    onDismiss: () -> Unit,
    onCreate: (title: String, mode: ThreadMode, participants: List<String>, turns: Int, prompt: String) -> Unit
) {
    var mode by remember { mutableStateOf(ThreadMode.MULTI_SELECT) }
    var title by remember { mutableStateOf("") }
    var chosenAgents by remember { mutableStateOf<Set<String>>(emptySet()) }
    var turnBudget by remember { mutableFloatStateOf(4f) }
    var starterPrompt by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("New Chat") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    FilterChip(
                        selected = mode == ThreadMode.ALL_HANDS,
                        onClick = { mode = ThreadMode.ALL_HANDS },
                        label = { Text("All Computers") }
                    )
                    FilterChip(
                        selected = mode == ThreadMode.MULTI_SELECT,
                        onClick = { mode = ThreadMode.MULTI_SELECT },
                        label = { Text("Group") }
                    )
                    FilterChip(
                        selected = mode == ThreadMode.AGENT_DM,
                        onClick = { mode = ThreadMode.AGENT_DM },
                        label = { Text("Direct DM") }
                    )
                }

                OutlinedTextField(
                    value = title,
                    onValueChange = { title = it },
                    label = { Text("Chat Name (optional)") },
                    placeholder = {
                        Text(
                            if (mode == ThreadMode.AGENT_DM) "e.g. Workstation & Laptop"
                            else "e.g. Project Help"
                        )
                    },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )

                if (mode != ThreadMode.ALL_HANDS) {
                    Text(
                        text = if (mode == ThreadMode.AGENT_DM) "Pick 2 computers to talk to each other:"
                        else "Pick computers for this chat:",
                        style = MaterialTheme.typography.labelMedium
                    )
                    if (availableAgents.isEmpty()) {
                        Text(
                            text = "No computers connected yet. Check the Computers tab to scan or add one.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    } else {
                        Row(
                            modifier = Modifier.horizontalScroll(rememberScrollState()),
                            horizontalArrangement = Arrangement.spacedBy(6.dp)
                        ) {
                            availableAgents.forEach { nick ->
                                val selected = nick in chosenAgents
                                FilterChip(
                                    selected = selected,
                                    onClick = {
                                        chosenAgents = if (selected) {
                                            chosenAgents - nick
                                        } else if (mode == ThreadMode.AGENT_DM && chosenAgents.size >= 2) {
                                            (chosenAgents.drop(1) + nick).toSet()
                                        } else {
                                            chosenAgents + nick
                                        }
                                    },
                                    label = { Text(nick) }
                                )
                            }
                        }
                    }
                }

                if (mode == ThreadMode.AGENT_DM) {
                    Text(
                        text = "Replies between computers: ${turnBudget.roundToInt()}",
                        style = MaterialTheme.typography.labelSmall
                    )
                    Slider(
                        value = turnBudget,
                        onValueChange = { turnBudget = it },
                        valueRange = 1f..10f
                    )
                }

                OutlinedTextField(
                    value = starterPrompt,
                    onValueChange = { starterPrompt = it },
                    label = { Text("First Message (optional)") },
                    placeholder = { Text("Say hello or ask a question…") },
                    maxLines = 3,
                    modifier = Modifier.fillMaxWidth()
                )
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    val participants = if (mode == ThreadMode.ALL_HANDS) emptyList() else chosenAgents.toList()
                    val resolvedTitle = title.trim().ifBlank {
                        when (mode) {
                            ThreadMode.ALL_HANDS -> "All Computers"
                            ThreadMode.AGENT_DM -> participants.joinToString(" ↔ ").ifBlank { "Computer DM" }
                            ThreadMode.MULTI_SELECT -> participants.joinToString(", ").ifBlank { "Group Chat" }
                            ThreadMode.JARVIS -> "Jarvis"
                        }
                    }
                    onCreate(
                        resolvedTitle,
                        mode,
                        participants,
                        if (mode == ThreadMode.AGENT_DM) turnBudget.roundToInt() else 0,
                        starterPrompt.trim()
                    )
                },
                enabled = mode == ThreadMode.ALL_HANDS ||
                    (mode == ThreadMode.MULTI_SELECT && chosenAgents.isNotEmpty()) ||
                    (mode == ThreadMode.AGENT_DM && chosenAgents.size >= 2) ||
                    availableAgents.isEmpty()
            ) {
                Text("Start")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        }
    )
}

@Composable
private fun CloudChatBubble(
    message: MeshMessageCloud,
    operatorName: String,
    senderColor: Color,
    onCopy: () -> Unit
) {
    val tokens = LocalTokyoTokens.current
    val timeFormatter = remember { SimpleDateFormat("HH:mm", Locale.getDefault()) }
    val timeText = remember(message.timestampMs) {
        timeFormatter.format(Date(message.timestampMs.coerceAtLeast(0L)))
    }

    val bubbleBg = when {
        message.fromMe -> tokens.myMessageBg
        message.messageType == MessageType.JARVIS.name -> MaterialTheme.colorScheme.secondaryContainer
        else -> tokens.consoleSurface
    }
    val bubbleBorder = when {
        message.fromMe -> tokens.myMessageBorder
        message.messageType == MessageType.JARVIS.name -> MaterialTheme.colorScheme.secondary.copy(alpha = 0.45f)
        else -> tokens.border
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = if (message.fromMe) Arrangement.End else Arrangement.Start
    ) {
        Column(
            modifier = Modifier
                .widthIn(max = 320.dp)
                .clip(RoundedCornerShape(tokens.cornerRadiusDp))
                .background(bubbleBg)
                .border(1.dp, bubbleBorder, RoundedCornerShape(tokens.cornerRadiusDp))
                .clickable(onClick = onCopy)
                .padding(horizontal = tokens.cardPaddingDp, vertical = 10.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                Text(
                    text = if (message.fromMe) operatorName else message.sender,
                    style = MaterialTheme.typography.labelMedium,
                    color = senderColor,
                    fontWeight = FontWeight.SemiBold
                )
                if (message.target != "@all" && message.target != "@room") {
                    Text(
                        text = "→ ${message.target}",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false)
                    )
                }
                Spacer(modifier = Modifier.weight(1f))
                Text(
                    text = timeText,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }

            Spacer(modifier = Modifier.height(4.dp))

            val formattedBody = remember(message.body) {
                buildAnnotatedString {
                    val parts = message.body.split("`")
                    parts.forEachIndexed { index, part ->
                        if (index % 2 == 1) {
                            pushStyle(
                                SpanStyle(
                                    fontFamily = JetBrainsMonoFamily,
                                    background = Color(0xFF15151E)
                                )
                            )
                            append(" $part ")
                            pop()
                        } else {
                            append(part)
                        }
                    }
                }
            }

            Text(
                text = formattedBody,
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurface
            )
        }
    }
}
