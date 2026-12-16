package com.example.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.History
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.RecordVoiceOver
import androidx.compose.material.icons.filled.SwapHoriz
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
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
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.example.ai.BlueprintPatchSpec
import com.example.ai.JarvisVoiceEngine
import com.example.ai.RulePatchSpec
import com.example.data.cloud.DynamicRuleCloud
import com.example.data.cloud.DynamicWidgetCloud
import com.example.model.LayoutDensity
import com.example.ui.MeshUiState
import com.example.ui.theme.JetBrainsMonoFamily
import com.example.ui.theme.LocalTokyoTokens
import com.example.ui.theme.parseHexColorOrDefault
import kotlin.math.roundToInt

@Composable
fun ForgeScreen(
    state: MeshUiState,
    onAskJarvisReshape: (String) -> Unit,
    onApplyPreset: (String) -> Unit,
    onApplyPatch: (BlueprintPatchSpec, String) -> Unit,
    onRollback: () -> Unit,
    onUpdateDensity: (LayoutDensity) -> Unit,
    onAddRule: (RulePatchSpec) -> Unit,
    onToggleRule: (DynamicRuleCloud) -> Unit,
    onDeleteRule: (String) -> Unit,
    onAddWidget: (title: String, widgetType: String, targetAgent: String, commandText: String, accentHex: String) -> Unit,
    onRunWidget: (DynamicWidgetCloud) -> Unit,
    onDeleteWidget: (String) -> Unit,
    onOpenSettings: () -> Unit,
    onSelectVoice: (String) -> Unit = {},
    onTestVoice: () -> Unit = {},
    onToggleJarvisAutonomous: (Boolean) -> Unit = {},
    modifier: Modifier = Modifier
) {
    val tokens = LocalTokyoTokens.current
    val bp = state.blueprint
    val jarvisAutonomous = state.jarvisAutonomousMode
    var reshapePrompt by rememberSaveable { mutableStateOf("") }
    var showRuleDialog by remember { mutableStateOf(false) }
    var showWidgetDialog by remember { mutableStateOf(false) }

    var cornerSlider by remember(bp.cornerRadiusDp) { mutableFloatStateOf(bp.cornerRadiusDp.toFloat()) }
    var fontScaleSlider by remember(bp.fontScale) { mutableFloatStateOf(bp.fontScale) }
    var voiceRateSlider by remember(bp.jarvisVoiceRate) { mutableFloatStateOf(bp.jarvisVoiceRate) }
    var voicePitchSlider by remember(bp.jarvisVoicePitch) { mutableFloatStateOf(bp.jarvisVoicePitch) }

    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .testTag("forge_screen"),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(tokens.itemSpacingDp)
    ) {
        // Header + Rollback
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "Customize",
                        style = MaterialTheme.typography.headlineSmall
                    )
                    Text(
                        text = "Change colors, layout, voice & quick actions anytime",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }

                if (state.blueprintHistory.isNotEmpty()) {
                    OutlinedButton(
                        onClick = onRollback,
                        modifier = Modifier.testTag("forge_rollback_button")
                    ) {
                        Icon(
                            imageVector = Icons.Filled.History,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Undo (${state.blueprintHistory.size})")
                    }
                }
            }
        }

        // AI Live Reshape Box
        item {
            Surface(
                color = MaterialTheme.colorScheme.surface,
                shape = RoundedCornerShape(tokens.cornerRadiusDp),
                modifier = Modifier
                    .fillMaxWidth()
                    .border(1.dp, tokens.borderBright, RoundedCornerShape(tokens.cornerRadiusDp))
            ) {
                Column(
                    modifier = Modifier.padding(tokens.cardPaddingDp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Filled.AutoAwesome,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(18.dp)
                        )
                        Text(
                            text = "Ask Jarvis to Reshape This App",
                            style = MaterialTheme.typography.titleSmall
                        )
                    }

                    OutlinedTextField(
                        value = reshapePrompt,
                        onValueChange = { reshapePrompt = it },
                        placeholder = {
                            Text("e.g. \"Make it crimson compact mode, hide telemetry bar, and auto-forward GPU prompts to Workstation\"")
                        },
                        minLines = 2,
                        maxLines = 4,
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("forge_ai_prompt_input")
                    )

                    Button(
                        onClick = {
                            val prompt = reshapePrompt.trim()
                            if (prompt.isNotEmpty()) {
                                onAskJarvisReshape(prompt)
                                reshapePrompt = ""
                            }
                        },
                        enabled = reshapePrompt.isNotBlank() && !state.jarvisThinking,
                        modifier = Modifier
                            .fillMaxWidth()
                            .minimumInteractiveComponentSize()
                            .testTag("forge_apply_ai_button")
                    ) {
                        Text(if (state.jarvisThinking) "Jarvis is reshaping…" else "Reshape App Live")
                    }
                }
            }
        }

        // Theme Presets + Live Surface Controls
        item {
            Surface(
                color = MaterialTheme.colorScheme.surface,
                shape = RoundedCornerShape(tokens.cornerRadiusDp),
                modifier = Modifier
                    .fillMaxWidth()
                    .border(1.dp, tokens.border, RoundedCornerShape(tokens.cornerRadiusDp))
            ) {
                Column(
                    modifier = Modifier.padding(tokens.cardPaddingDp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = "Theme: ${bp.themeName}",
                            style = MaterialTheme.typography.titleSmall
                        )
                        Text(
                            text = "${bp.primaryHex} · ${bp.accentHex}",
                            style = MaterialTheme.typography.labelSmall,
                            fontFamily = JetBrainsMonoFamily,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }

                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        val presets = listOf(
                            Triple("Obsidian Jarvis", "#7AA2F7", "obsidian"),
                            Triple("Crimson Reactor", "#FF4D6D", "crimson"),
                            Triple("Phosphor Matrix", "#4ADE80", "matrix"),
                            Triple("Jarvis Gold HUD", "#F59E0B", "gold")
                        )
                        presets.forEach { (title, hex, key) ->
                            val swatch = parseHexColorOrDefault(hex, MaterialTheme.colorScheme.primary)
                            val selected = bp.themeName.equals(title, ignoreCase = true)
                            Surface(
                                color = if (selected) swatch.copy(alpha = 0.22f) else tokens.consoleSurface,
                                shape = RoundedCornerShape(999.dp),
                                modifier = Modifier
                                    .minimumInteractiveComponentSize()
                                    .border(
                                        1.dp,
                                        if (selected) swatch else tokens.border,
                                        RoundedCornerShape(999.dp)
                                    )
                                    .clip(RoundedCornerShape(999.dp))
                                    .clickable { onApplyPreset(key) }
                                    .testTag("preset_$key")
                            ) {
                                Row(
                                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                                ) {
                                    Box(
                                        modifier = Modifier
                                            .size(10.dp)
                                            .clip(CircleShape)
                                            .background(swatch)
                                    )
                                    Text(
                                        text = title,
                                        style = MaterialTheme.typography.labelMedium
                                    )
                                }
                            }
                        }
                    }

                    // Layout Density
                    Text(
                        text = "Layout Density",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        LayoutDensity.entries.forEach { density ->
                            FilterChip(
                                selected = bp.layoutDensity == density,
                                onClick = { onUpdateDensity(density) },
                                label = { Text(density.name.lowercase().replaceFirstChar { it.uppercase() }) },
                                modifier = Modifier.testTag("density_${density.name.lowercase()}")
                            )
                        }
                    }

                    // Corner radius & Font scale
                    Column {
                        Text(
                            text = "Corner Radius: ${cornerSlider.roundToInt()}dp",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                        Slider(
                            value = cornerSlider,
                            onValueChange = { cornerSlider = it },
                            valueRange = 2f..28f,
                            onValueChangeFinished = {
                                onApplyPatch(
                                    BlueprintPatchSpec(cornerRadiusDp = cornerSlider.roundToInt()),
                                    "Corner ${cornerSlider.roundToInt()}dp"
                                )
                            }
                        )
                    }

                    Column {
                        Text(
                            text = "Typography Scale: ${"%.2f".format(fontScaleSlider)}x",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                        Slider(
                            value = fontScaleSlider,
                            onValueChange = { fontScaleSlider = it },
                            valueRange = 0.85f..1.35f,
                            onValueChangeFinished = {
                                onApplyPatch(
                                    BlueprintPatchSpec(fontScale = fontScaleSlider),
                                    "Scale ${"%.2f".format(fontScaleSlider)}"
                                )
                            }
                        )
                    }

                    // Telemetry bar & Jarvis Orb visibility + Tab order
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text("Show Top Telemetry Bar", style = MaterialTheme.typography.bodyMedium)
                        Switch(
                            checked = bp.showTelemetryBar,
                            onCheckedChange = { show ->
                                onApplyPatch(BlueprintPatchSpec(showTelemetryBar = show), "Telemetry bar")
                            }
                        )
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text("Show Jarvis Voice Orb", style = MaterialTheme.typography.bodyMedium)
                        Switch(
                            checked = bp.showJarvisOrb,
                            onCheckedChange = { show ->
                                onApplyPatch(BlueprintPatchSpec(showJarvisOrb = show), "Jarvis orb")
                            }
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        OutlinedButton(
                            onClick = {
                                val rotated = if (bp.tabOrder.size > 1) {
                                    bp.tabOrder.drop(1) + bp.tabOrder.first()
                                } else bp.tabOrder
                                onApplyPatch(BlueprintPatchSpec(tabOrder = rotated), "Reorder tabs")
                            },
                            modifier = Modifier.weight(1f)
                        ) {
                            Icon(
                                imageVector = Icons.Filled.SwapHoriz,
                                contentDescription = null,
                                modifier = Modifier.size(16.dp)
                            )
                            Spacer(modifier = Modifier.width(6.dp))
                            Text("Rotate Tabs")
                        }
                        OutlinedButton(
                            onClick = onOpenSettings,
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Tailscale & Sign Out")
                        }
                    }

                    // Voice model selector, test, pitch / rate
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Text(
                                text = "Jarvis Voice Model",
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                            OutlinedButton(
                                onClick = onTestVoice,
                                modifier = Modifier.testTag("forge_test_voice_button")
                            ) {
                                Icon(
                                    imageVector = Icons.Filled.RecordVoiceOver,
                                    contentDescription = null,
                                    modifier = Modifier.size(15.dp)
                                )
                                Spacer(modifier = Modifier.width(6.dp))
                                Text("Test Jarvis Voice")
                            }
                        }

                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .horizontalScroll(rememberScrollState()),
                            horizontalArrangement = Arrangement.spacedBy(6.dp)
                        ) {
                            JarvisVoiceEngine.AVAILABLE_VOICES.forEach { (voiceId, label) ->
                                FilterChip(
                                    selected = state.settings.jarvisVoiceName.equals(voiceId, ignoreCase = true),
                                    onClick = { onSelectVoice(voiceId) },
                                    label = { Text(label) },
                                    modifier = Modifier.testTag("forge_voice_${voiceId.lowercase()}")
                                )
                            }
                        }

                        Text(
                            text = "Jarvis Voice Rate (${"%.2f".format(voiceRateSlider)}) & Pitch (${"%.2f".format(voicePitchSlider)})",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                        Slider(
                            value = voiceRateSlider,
                            onValueChange = { voiceRateSlider = it },
                            valueRange = 0.7f..1.4f,
                            onValueChangeFinished = {
                                onApplyPatch(BlueprintPatchSpec(jarvisVoiceRate = voiceRateSlider), "Voice rate")
                            }
                        )
                        Slider(
                            value = voicePitchSlider,
                            onValueChange = { voicePitchSlider = it },
                            valueRange = 0.65f..1.3f,
                            onValueChangeFinished = {
                                onApplyPatch(BlueprintPatchSpec(jarvisVoicePitch = voicePitchSlider), "Voice pitch")
                            }
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Text(
                                text = "Jarvis Autonomous Mode",
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                            Switch(
                                checked = jarvisAutonomous,
                                onCheckedChange = { onToggleJarvisAutonomous(it) }
                            )
                        }
                    }
                }
            }
        }

        // Dynamic Automation Rules
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "Behavioral Rules (${state.rules.size})",
                    style = MaterialTheme.typography.titleMedium
                )
                OutlinedButton(
                    onClick = { showRuleDialog = true },
                    modifier = Modifier.testTag("add_rule_button")
                ) {
                    Icon(Icons.Filled.Add, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("Add Rule")
                }
            }
        }

        if (state.rules.isEmpty()) {
            item {
                Text(
                    text = "No live automation rules yet. Add one manually or ask Jarvis (e.g., \"When someone mentions GPU, forward to Workstation\").",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        } else {
            items(state.rules, key = { it.id }) { rule ->
                Surface(
                    color = MaterialTheme.colorScheme.surface,
                    shape = RoundedCornerShape(tokens.cornerRadiusDp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .border(1.dp, tokens.border, RoundedCornerShape(tokens.cornerRadiusDp))
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(rule.name, style = MaterialTheme.typography.titleSmall)
                            Text(
                                text = "${rule.triggerType} (${rule.triggerFilter.ifBlank { "any" }}) → ${rule.actionType} (${rule.actionTarget})",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        Switch(
                            checked = rule.enabled,
                            onCheckedChange = { onToggleRule(rule) }
                        )
                        IconButton(onClick = { onDeleteRule(rule.id) }) {
                            Icon(
                                imageVector = Icons.Filled.DeleteOutline,
                                contentDescription = "Delete rule",
                                tint = tokens.offline
                            )
                        }
                    }
                }
            }
        }

        // Dynamic HUD Widgets
        item {
            Spacer(modifier = Modifier.height(4.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "Dynamic HUD Widgets (${state.widgets.size})",
                    style = MaterialTheme.typography.titleMedium
                )
                OutlinedButton(
                    onClick = { showWidgetDialog = true },
                    modifier = Modifier.testTag("add_widget_button")
                ) {
                    Icon(Icons.Filled.Add, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("Add Widget")
                }
            }
        }

        if (state.widgets.isEmpty()) {
            item {
                Text(
                    text = "Add 1-tap macro buttons or banners that appear directly inside your Mesh chat HUD.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        } else {
            items(state.widgets, key = { it.id }) { widget ->
                val accent = parseHexColorOrDefault(widget.accentHex, MaterialTheme.colorScheme.primary)
                Surface(
                    color = MaterialTheme.colorScheme.surface,
                    shape = RoundedCornerShape(tokens.cornerRadiusDp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .border(1.dp, accent.copy(alpha = 0.45f), RoundedCornerShape(tokens.cornerRadiusDp))
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(widget.title, style = MaterialTheme.typography.titleSmall, color = accent)
                            Text(
                                text = "→ ${widget.targetAgent}: ${widget.commandText}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        IconButton(onClick = { onRunWidget(widget) }) {
                            Icon(
                                imageVector = Icons.Filled.PlayArrow,
                                contentDescription = "Run widget",
                                tint = tokens.online
                            )
                        }
                        IconButton(onClick = { onDeleteWidget(widget.id) }) {
                            Icon(
                                imageVector = Icons.Filled.DeleteOutline,
                                contentDescription = "Delete widget",
                                tint = tokens.offline
                            )
                        }
                    }
                }
            }
        }

        item { Spacer(modifier = Modifier.height(24.dp)) }
    }

    if (showRuleDialog) {
        AddRuleDialog(
            onDismiss = { showRuleDialog = false },
            onConfirm = { spec ->
                onAddRule(spec)
                showRuleDialog = false
            }
        )
    }

    if (showWidgetDialog) {
        AddWidgetDialog(
            onDismiss = { showWidgetDialog = false },
            onConfirm = { title, target, cmd ->
                onAddWidget(title, "QUICK_PROMPT", target, cmd, state.blueprint.primaryHex)
                showWidgetDialog = false
            }
        )
    }
}

@Composable
private fun AddRuleDialog(
    onDismiss: () -> Unit,
    onConfirm: (RulePatchSpec) -> Unit
) {
    var name by remember { mutableStateOf("") }
    var keyword by remember { mutableStateOf("") }
    var target by remember { mutableStateOf("hermes-node") }
    var payload by remember { mutableStateOf("Analyze this and reply concisely") }
    var actionType by remember { mutableStateOf("FORWARD_TO_AGENT") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Add Live Behavioral Rule") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text("Rule Name") },
                    placeholder = { Text("Route GPU tasks to Workstation") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                OutlinedTextField(
                    value = keyword,
                    onValueChange = { keyword = it },
                    label = { Text("Trigger Keyword (blank = all msgs)") },
                    placeholder = { Text("gpu") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(
                        selected = actionType == "FORWARD_TO_AGENT",
                        onClick = { actionType = "FORWARD_TO_AGENT" },
                        label = { Text("Forward") }
                    )
                    FilterChip(
                        selected = actionType == "SPEAK_TTS",
                        onClick = { actionType = "SPEAK_TTS" },
                        label = { Text("Speak TTS") }
                    )
                }
                OutlinedTextField(
                    value = target,
                    onValueChange = { target = it },
                    label = { Text("Target Agent") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                OutlinedTextField(
                    value = payload,
                    onValueChange = { payload = it },
                    label = { Text("Instruction / Prefix") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    onConfirm(
                        RulePatchSpec(
                            name = name.ifBlank { "Live Rule" },
                            triggerType = if (keyword.isBlank()) "ON_MESSAGE_RECEIVED" else "ON_KEYWORD",
                            triggerFilter = keyword.trim(),
                            actionType = actionType,
                            actionTarget = target.trim().ifBlank { "@all" },
                            actionPayload = payload.trim()
                        )
                    )
                },
                enabled = name.isNotBlank() || keyword.isNotBlank()
            ) {
                Text("Activate")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        }
    )
}

@Composable
private fun AddWidgetDialog(
    onDismiss: () -> Unit,
    onConfirm: (title: String, target: String, cmd: String) -> Unit
) {
    var title by remember { mutableStateOf("") }
    var target by remember { mutableStateOf("@all") }
    var cmd by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Add HUD Quick Action") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = title,
                    onValueChange = { title = it },
                    label = { Text("Button Label") },
                    placeholder = { Text("Workstation GPU Check") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                OutlinedTextField(
                    value = target,
                    onValueChange = { target = it },
                    label = { Text("Target Agent or @all") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                OutlinedTextField(
                    value = cmd,
                    onValueChange = { cmd = it },
                    label = { Text("Prompt to Send") },
                    placeholder = { Text("Report nvidia-smi utilization and temperatures") },
                    modifier = Modifier.fillMaxWidth()
                )
            }
        },
        confirmButton = {
            Button(
                onClick = { onConfirm(title.trim(), target.trim().ifBlank { "@all" }, cmd.trim()) },
                enabled = title.isNotBlank() && cmd.isNotBlank()
            ) {
                Text("Add Widget")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        }
    )
}
