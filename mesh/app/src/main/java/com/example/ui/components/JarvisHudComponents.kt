package com.example.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Bolt
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.WarningAmber
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.example.data.cloud.DynamicWidgetCloud
import com.example.model.BootStepEvent
import com.example.model.BootStepStatus
import com.example.ui.theme.JetBrainsMonoFamily
import com.example.ui.theme.LocalTokyoTokens
import com.example.ui.theme.parseHexColorOrDefault

/**
 * Compact 1-line status banner shown ONLY while Jarvis is actively listening, thinking, or speaking.
 * Takes zero screen space when idle.
 */
@Composable
fun JarvisActiveStatusBanner(
    isListening: Boolean,
    isSpeaking: Boolean,
    isThinking: Boolean,
    partialTranscript: String,
    onStopListening: () -> Unit,
    onStopSpeaking: () -> Unit,
    modifier: Modifier = Modifier
) {
    val active = isListening || isSpeaking || isThinking
    val tokens = LocalTokyoTokens.current

    AnimatedVisibility(
        visible = active,
        enter = expandVertically(),
        exit = shrinkVertically(),
        modifier = modifier
    ) {
        val accent = when {
            isListening -> tokens.online
            isThinking -> tokens.working
            else -> MaterialTheme.colorScheme.secondary
        }
        val text = when {
            isListening -> partialTranscript.ifBlank { "Jarvis is listening…" }
            isThinking -> "Jarvis is thinking…"
            else -> "Jarvis speaking…"
        }

        Surface(
            color = accent.copy(alpha = 0.12f),
            modifier = Modifier
                .fillMaxWidth()
                .testTag("jarvis_active_banner")
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                if (isThinking && !isListening) {
                    CircularProgressIndicator(
                        strokeWidth = 2.dp,
                        color = accent,
                        modifier = Modifier.size(14.dp)
                    )
                } else {
                    Icon(
                        imageVector = Icons.Filled.GraphicEq,
                        contentDescription = null,
                        tint = accent,
                        modifier = Modifier.size(16.dp)
                    )
                }
                Text(
                    text = text,
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                if (isListening || isSpeaking) {
                    TextButton(
                        onClick = { if (isListening) onStopListening() else onStopSpeaking() },
                        modifier = Modifier.testTag("jarvis_stop_button")
                    ) {
                        Icon(
                            imageVector = Icons.Filled.Stop,
                            contentDescription = "Stop",
                            tint = accent,
                            modifier = Modifier.size(15.dp)
                        )
                        Text(
                            text = "Stop",
                            style = MaterialTheme.typography.labelSmall,
                            color = accent
                        )
                    }
                }
            }
        }
    }
}

/**
 * Slim 1-line scanning banner visible only while auto-discovery is actively running.
 */
@Composable
fun ScanningProgressBanner(
    isScanning: Boolean,
    steps: List<BootStepEvent>,
    onOpenDetails: () -> Unit,
    onDismiss: () -> Unit,
    modifier: Modifier = Modifier
) {
    val tokens = LocalTokyoTokens.current
    val latest = steps.lastOrNull()

    AnimatedVisibility(
        visible = isScanning && latest != null,
        enter = expandVertically(),
        exit = shrinkVertically(),
        modifier = modifier
    ) {
        Surface(
            color = MaterialTheme.colorScheme.primary.copy(alpha = 0.10f),
            modifier = Modifier
                .fillMaxWidth()
                .clickable(onClick = onOpenDetails)
                .testTag("boot_discovery_banner")
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(start = 14.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                CircularProgressIndicator(
                    strokeWidth = 2.dp,
                    color = tokens.working,
                    modifier = Modifier.size(13.dp)
                )
                Text(
                    text = latest?.title ?: "Scanning Tailnet & LAN…",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                IconButton(onClick = onDismiss) {
                    Icon(
                        imageVector = Icons.Filled.Close,
                        contentDescription = "Hide scan status",
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.size(15.dp)
                    )
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BootDiagnosticsSheet(
    steps: List<BootStepEvent>,
    isScanning: Boolean,
    onRescan: () -> Unit,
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
                .padding(horizontal = 20.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "Mesh Discovery Log",
                    style = MaterialTheme.typography.titleLarge
                )
                OutlinedButton(
                    onClick = onRescan,
                    enabled = !isScanning,
                    modifier = Modifier.testTag("rescan_mesh_button")
                ) {
                    Icon(
                        imageVector = Icons.Filled.Refresh,
                        contentDescription = null,
                        modifier = Modifier.size(16.dp)
                    )
                    Text(
                        text = if (isScanning) " Scanning…" else " Rescan",
                        style = MaterialTheme.typography.labelMedium
                    )
                }
            }

            if (steps.isEmpty()) {
                Text(
                    text = "No discovery steps recorded yet. Tap Rescan to probe Tailscale & LAN.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            } else {
                steps.forEach { step ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(tokens.consoleSurface)
                            .border(1.dp, tokens.border, RoundedCornerShape(10.dp))
                            .padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        when (step.status) {
                            BootStepStatus.RUNNING, BootStepStatus.PENDING -> CircularProgressIndicator(
                                strokeWidth = 2.dp,
                                color = tokens.working,
                                modifier = Modifier.size(16.dp)
                            )
                            BootStepStatus.SUCCESS -> Icon(
                                imageVector = Icons.Filled.CheckCircle,
                                contentDescription = null,
                                tint = tokens.online,
                                modifier = Modifier.size(18.dp)
                            )
                            BootStepStatus.WARNING -> Icon(
                                imageVector = Icons.Filled.WarningAmber,
                                contentDescription = null,
                                tint = tokens.working,
                                modifier = Modifier.size(18.dp)
                            )
                        }
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = step.title,
                                style = MaterialTheme.typography.labelMedium,
                                fontFamily = JetBrainsMonoFamily,
                                color = MaterialTheme.colorScheme.onSurface
                            )
                            Text(
                                text = step.detail,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    }
                }
            }
            Spacer(modifier = Modifier.height(16.dp))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DynamicWidgetsSheet(
    widgets: List<DynamicWidgetCloud>,
    onRunWidget: (DynamicWidgetCloud) -> Unit,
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
                .padding(horizontal = 20.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Text(
                text = "Quick Macros",
                style = MaterialTheme.typography.titleLarge
            )
            widgets.forEach { widget ->
                val accent = parseHexColorOrDefault(widget.accentHex, MaterialTheme.colorScheme.primary)
                Surface(
                    color = accent.copy(alpha = 0.12f),
                    shape = RoundedCornerShape(tokens.cornerRadiusDp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .minimumInteractiveComponentSize()
                        .border(1.dp, accent.copy(alpha = 0.45f), RoundedCornerShape(tokens.cornerRadiusDp))
                        .clip(RoundedCornerShape(tokens.cornerRadiusDp))
                        .clickable {
                            onRunWidget(widget)
                            onDismiss()
                        }
                        .testTag("dynamic_widget_${widget.id}")
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Filled.Bolt,
                            contentDescription = null,
                            tint = accent,
                            modifier = Modifier.size(18.dp)
                        )
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = widget.title,
                                style = MaterialTheme.typography.titleSmall,
                                color = MaterialTheme.colorScheme.onSurface,
                                fontWeight = FontWeight.SemiBold
                            )
                            if (widget.commandText.isNotBlank()) {
                                Text(
                                    text = widget.commandText,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis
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
