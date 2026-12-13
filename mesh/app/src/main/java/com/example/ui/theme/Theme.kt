package com.example.ui.theme

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.example.model.LayoutDensity
import com.example.model.LiveBlueprintState

@Immutable
data class TokyoConsoleTokens(
    val border: Color = HairlineBorder,
    val borderBright: Color = HairlineBright,
    val consoleSurface: Color = SurfaceConsole,
    val elevatedSurface: Color = SurfaceElevated,
    val online: Color = PhosphorGreen,
    val working: Color = TokyoAmber,
    val offline: Color = TokyoRed,
    val accentBlue: Color = TokyoBlue,
    val accentSecondary: Color = TokyoTeal,
    val myMessageBg: Color = MyMessageBg,
    val myMessageBorder: Color = MyMessageBorder,
    val agentPalette: List<Color> = AgentAccentPalette,
    val cardPaddingDp: Dp = 14.dp,
    val itemSpacingDp: Dp = 10.dp,
    val cornerRadiusDp: Dp = 14.dp
)

val LocalTokyoTokens = staticCompositionLocalOf { TokyoConsoleTokens() }

fun parseHexColorOrDefault(hex: String, fallback: Color): Color {
    return runCatching {
        val clean = hex.trim().removePrefix("#")
        val value = clean.toLong(16)
        when (clean.length) {
            6 -> Color(0xFF000000L or value)
            8 -> Color(value)
            else -> fallback
        }
    }.getOrDefault(fallback)
}

@Composable
fun HermesMeshTheme(
    blueprint: LiveBlueprintState = LiveBlueprintState(),
    content: @Composable () -> Unit
) {
    val targetPrimary = parseHexColorOrDefault(blueprint.primaryHex, TokyoBlue)
    val targetBg = parseHexColorOrDefault(blueprint.backgroundHex, BgObsidian)
    val targetSurface = parseHexColorOrDefault(blueprint.surfaceHex, PanelMidnight)
    val targetAccent = parseHexColorOrDefault(blueprint.accentHex, TokyoTeal)

    val primary by animateColorAsState(targetPrimary, tween(350), label = "primaryColor")
    val background by animateColorAsState(targetBg, tween(350), label = "bgColor")
    val surface by animateColorAsState(targetSurface, tween(350), label = "surfaceColor")
    val accent by animateColorAsState(targetAccent, tween(350), label = "accentColor")

    val consoleSurface = Color(
        red = (surface.red + 0.04f).coerceIn(0f, 1f),
        green = (surface.green + 0.04f).coerceIn(0f, 1f),
        blue = (surface.blue + 0.06f).coerceIn(0f, 1f),
        alpha = 1f
    )
    val elevatedSurface = Color(
        red = (surface.red + 0.08f).coerceIn(0f, 1f),
        green = (surface.green + 0.08f).coerceIn(0f, 1f),
        blue = (surface.blue + 0.11f).coerceIn(0f, 1f),
        alpha = 1f
    )
    val border = Color(
        red = (surface.red + 0.10f).coerceIn(0f, 1f),
        green = (surface.green + 0.10f).coerceIn(0f, 1f),
        blue = (surface.blue + 0.14f).coerceIn(0f, 1f),
        alpha = 1f
    )
    val onPrimary = if (primary.luminance() > 0.45f) BgObsidian else TextPrimary
    val onSecondary = if (accent.luminance() > 0.45f) BgObsidian else TextPrimary

    val dynamicScheme = darkColorScheme(
        primary = primary,
        onPrimary = onPrimary,
        primaryContainer = primary.copy(alpha = 0.22f),
        onPrimaryContainer = TextPrimary,
        secondary = accent,
        onSecondary = onSecondary,
        secondaryContainer = accent.copy(alpha = 0.18f),
        onSecondaryContainer = accent,
        tertiary = TokyoPurple,
        onTertiary = BgObsidian,
        background = background,
        onBackground = TextPrimary,
        surface = surface,
        onSurface = TextPrimary,
        surfaceVariant = consoleSurface,
        onSurfaceVariant = TextMuted,
        outline = border,
        outlineVariant = HairlineBright,
        error = TokyoRed,
        onError = BgObsidian,
        errorContainer = Color(0xFF3A1D26),
        onErrorContainer = TokyoRed
    )

    val cornerDp = blueprint.cornerRadiusDp.coerceIn(0, 32).dp
    val dynamicShapes = Shapes(
        small = RoundedCornerShape((blueprint.cornerRadiusDp / 2).coerceIn(2, 16).dp),
        medium = RoundedCornerShape(cornerDp),
        large = RoundedCornerShape((blueprint.cornerRadiusDp + 4).coerceIn(4, 32).dp)
    )

    val scale = blueprint.fontScale.coerceIn(0.8f, 1.5f)
    val dynamicTypography = Typography(
        headlineSmall = AppTypography.headlineSmall.copy(
            fontSize = AppTypography.headlineSmall.fontSize * scale,
            lineHeight = AppTypography.headlineSmall.lineHeight * scale
        ),
        titleMedium = AppTypography.titleMedium.copy(
            fontSize = AppTypography.titleMedium.fontSize * scale,
            lineHeight = AppTypography.titleMedium.lineHeight * scale
        ),
        titleSmall = AppTypography.titleSmall.copy(
            fontSize = AppTypography.titleSmall.fontSize * scale,
            lineHeight = AppTypography.titleSmall.lineHeight * scale
        ),
        bodyLarge = AppTypography.bodyLarge.copy(
            fontSize = AppTypography.bodyLarge.fontSize * scale,
            lineHeight = AppTypography.bodyLarge.lineHeight * scale
        ),
        bodyMedium = AppTypography.bodyMedium.copy(
            fontSize = AppTypography.bodyMedium.fontSize * scale,
            lineHeight = AppTypography.bodyMedium.lineHeight * scale
        ),
        bodySmall = AppTypography.bodySmall.copy(
            fontSize = AppTypography.bodySmall.fontSize * scale,
            lineHeight = AppTypography.bodySmall.lineHeight * scale
        ),
        labelLarge = AppTypography.labelLarge.copy(
            fontSize = AppTypography.labelLarge.fontSize * scale,
            lineHeight = AppTypography.labelLarge.lineHeight * scale
        ),
        labelMedium = AppTypography.labelMedium.copy(
            fontSize = AppTypography.labelMedium.fontSize * scale,
            lineHeight = AppTypography.labelMedium.lineHeight * scale
        ),
        labelSmall = AppTypography.labelSmall.copy(
            fontSize = AppTypography.labelSmall.fontSize * scale,
            lineHeight = AppTypography.labelSmall.lineHeight * scale
        )
    )

    val (cardPad, spacing) = when (blueprint.layoutDensity) {
        LayoutDensity.COMPACT -> 10.dp to 6.dp
        LayoutDensity.BALANCED -> 14.dp to 10.dp
        LayoutDensity.SPACIOUS -> 18.dp to 14.dp
    }

    val tokens = TokyoConsoleTokens(
        border = border,
        borderBright = primary.copy(alpha = 0.45f),
        consoleSurface = consoleSurface,
        elevatedSurface = elevatedSurface,
        accentBlue = primary,
        accentSecondary = accent,
        myMessageBg = primary.copy(alpha = 0.16f),
        myMessageBorder = primary.copy(alpha = 0.45f),
        cardPaddingDp = cardPad,
        itemSpacingDp = spacing,
        cornerRadiusDp = cornerDp
    )

    CompositionLocalProvider(LocalTokyoTokens provides tokens) {
        MaterialTheme(
            colorScheme = dynamicScheme,
            typography = dynamicTypography,
            shapes = dynamicShapes,
            content = content
        )
    }
}
