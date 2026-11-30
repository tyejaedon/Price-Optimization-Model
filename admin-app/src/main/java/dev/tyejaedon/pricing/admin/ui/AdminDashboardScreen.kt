package dev.tyejaedon.pricing.admin.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.HelpOutline
import androidx.compose.material.icons.filled.Analytics
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.Group
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.tyejaedon.pricing.admin.BuildConfig
import dev.tyejaedon.pricing.admin.data.network.dto.AdminProfileDTO
import dev.tyejaedon.pricing.admin.data.network.dto.GridSearchConfigDTO
import dev.tyejaedon.pricing.admin.domain.AdminAnalytics
import dev.tyejaedon.pricing.admin.domain.AdminInsight
import dev.tyejaedon.pricing.admin.domain.DistributionShare
import dev.tyejaedon.pricing.admin.domain.FeedbackAnalytics
import dev.tyejaedon.pricing.admin.domain.InsightSeverity
import dev.tyejaedon.pricing.admin.domain.OperationTelemetry
import dev.tyejaedon.pricing.admin.viewmodel.AdminDashboardUiState
import dev.tyejaedon.pricing.admin.viewmodel.AdminTab
import dev.tyejaedon.pricing.admin.viewmodel.AdminViewModel
import dev.tyejaedon.pricing.designsystem.GlassCard
import dev.tyejaedon.pricing.designsystem.GlassFloatingNavDock
import dev.tyejaedon.pricing.designsystem.GlassInsetDivider
import dev.tyejaedon.pricing.designsystem.GlassModalBottomSheet
import dev.tyejaedon.pricing.designsystem.GlassPrimaryButton
import dev.tyejaedon.pricing.designsystem.GlassSecondaryButton
import dev.tyejaedon.pricing.designsystem.GlassStatusBadge
import dev.tyejaedon.pricing.designsystem.GlassSwitch
import dev.tyejaedon.pricing.designsystem.GlassTextField
import dev.tyejaedon.pricing.designsystem.LocalOneUiGlassColors
import dev.tyejaedon.pricing.designsystem.OneUiEmptyStateCard
import dev.tyejaedon.pricing.designsystem.OneUiGlassScaffold
import dev.tyejaedon.pricing.designsystem.OneUiSpacing
import dev.tyejaedon.pricing.designsystem.recessedGlassWell
import java.util.Locale
import kotlin.math.roundToInt

@Composable
fun AdminDashboardScreen(
    viewModel: AdminViewModel,
    demoMode: Boolean = false,
) {
    val state by viewModel.dashboardState.collectAsStateWithLifecycle()

    LaunchedEffect(demoMode) {
        if (demoMode) {
            viewModel.refreshAll()
        }
    }

    AdminDashboardScreenContent(
        state = state,
        demoMode = demoMode,
        onRefreshAll = viewModel::refreshAll,
        onLock = viewModel::lock,
        onSelectTab = viewModel::selectTab,
        onUpdateTuning = viewModel::updateTuning,
        onTriggerRetrain = viewModel::triggerRetrain,
        onPollRetrainStatus = viewModel::pollRetrainStatus,
        onSeedPlatformMentors = viewModel::seedPlatformMentors,
        onDeleteProfile = viewModel::deleteProfile,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AdminDashboardScreenContent(
    state: AdminDashboardUiState,
    demoMode: Boolean = false,
    onRefreshAll: () -> Unit = {},
    onLock: () -> Unit = {},
    onSelectTab: (AdminTab) -> Unit = {},
    onUpdateTuning: (GridSearchConfigDTO) -> Unit = {},
    onTriggerRetrain: () -> Unit = {},
    onPollRetrainStatus: () -> Unit = {},
    onSeedPlatformMentors: () -> Unit = {},
    onDeleteProfile: (String) -> Unit = {},
) {
    val glass = LocalOneUiGlassColors.current
    var showGlossary by remember { mutableStateOf(false) }
    var glossaryInitialQuery by remember { mutableStateOf("") }

    if (showGlossary) {
        AdminGlossaryBottomSheet(
            onDismissRequest = { showGlossary = false },
            initialQuery = glossaryInitialQuery,
        )
    }

    OneUiGlassScaffold(
        title = "Pricing MLOps Console",
        actions = {
            Row(
                horizontalArrangement = Arrangement.spacedBy(OneUiSpacing.Small),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(
                    onClick = {
                        glossaryInitialQuery = ""
                        showGlossary = true
                    },
                ) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.HelpOutline,
                        contentDescription = "Open MLOps Glossary",
                        tint = glass.textPrimary,
                    )
                }
                GlassSecondaryButton(text = "Sync Now", onClick = onRefreshAll)
                if (!demoMode) {
                    GlassSecondaryButton(text = "Lock", onClick = onLock)
                }
            }
        },
        bottomBar = {
            GlassFloatingNavDock(
                items = AdminTab.entries,
                selectedItem = state.selectedTab,
                onSelectItem = onSelectTab,
                labelProvider = { it.label },
            )
        },
    ) { padding ->
        Column(
            modifier =
                Modifier
                    .fillMaxSize()
                    .padding(padding)
                    .padding(horizontal = OneUiSpacing.Medium)
                    .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Medium),
        ) {
            if (state.isLoading) {
                LinearProgressIndicator(
                    modifier = Modifier.fillMaxWidth(),
                    color = glass.primaryAccent,
                    trackColor = glass.recessedWellFill,
                )
            }
            state.statusMessage?.let {
                GlassStatusBadge(text = it, tint = glass.successTint)
            }
            state.errorMessage?.let {
                GlassStatusBadge(text = it, tint = glass.errorTint)
            }

            when (state.selectedTab) {
                AdminTab.OVERVIEW -> OverviewTab(state = state, demoMode = demoMode)
                AdminTab.MLOPS ->
                    MlopsTab(
                        state = state,
                        onUpdateTuning = onUpdateTuning,
                        onTriggerRetrain = onTriggerRetrain,
                        onPollRetrainStatus = onPollRetrainStatus,
                        onOpenGlossary = { query ->
                            glossaryInitialQuery = query
                            showGlossary = true
                        },
                    )
                AdminTab.DRIFT -> DriftTab(state)
                AdminTab.PROFILES ->
                    ProfilesTab(
                        state = state,
                        onSeedPlatformMentors = onSeedPlatformMentors,
                        onDeleteProfile = onDeleteProfile,
                    )
            }
            Spacer(modifier = Modifier.height(OneUiSpacing.Medium))
        }
    }
}

@Composable
private fun OverviewTab(
    state: AdminDashboardUiState,
    demoMode: Boolean,
) {
    val glass = LocalOneUiGlassColors.current
    val telemetry = remember(state.metrics) { AdminAnalytics.parseOperationTelemetry(state.metrics?.metrics) }
    val feedbackAnalytics =
        remember(state.feedback, state.history) {
            AdminAnalytics.computeFeedbackAnalytics(state.feedback, state.history)
        }
    val insights =
        remember(state.health, state.artifacts, state.drift, feedbackAnalytics, telemetry) {
            AdminAnalytics.buildActionableInsights(
                health = state.health,
                artifacts = state.artifacts,
                drift = state.drift,
                feedbackAnalytics = feedbackAnalytics,
                telemetry = telemetry,
            )
        }

    if (insights.isNotEmpty()) {
        InsightsCard(title = "Operational Insights", insights = insights)
    }

    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Service Health", style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
                GlassStatusBadge(
                    text = state.health?.status ?: "Unknown",
                    tint = if (state.health?.modelsLoaded == true) glass.successTint else glass.warningTint,
                )
            }
            GlassInsetDivider(startIndent = 0.dp)
            Text("Status: ${state.health?.status ?: "Unknown"}", color = glass.textSecondary)
            Text("Models Loaded: ${state.health?.modelsLoaded ?: false}", color = glass.textSecondary)
            Text("Unit: ${state.health?.unit ?: "KES/hour"}", color = glass.textSecondary)
            Text(
                text =
                    if (!demoMode && BuildConfig.USE_LIVE_BACKEND) {
                        "Endpoint: Live (${BuildConfig.PRICING_API_BASE_URL})"
                    } else {
                        "Endpoint: Offline Demo Mode"
                    },
                style = MaterialTheme.typography.bodySmall,
                color = glass.textMuted,
            )
        }
    }

    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Text("Artifact Provenance", style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
            GlassInsetDivider(startIndent = 0.dp)
            Text("Version: ${state.artifacts?.artifactVersion ?: "Unavailable"}", color = glass.textSecondary)
            Text("Dataset: ${state.artifacts?.datasetVersion ?: "Unavailable"}", color = glass.textSecondary)
            Text("Validation: ${state.artifacts?.validationStatus ?: "Unavailable"}", color = glass.textSecondary)
            state.artifacts?.loadError?.let {
                GlassStatusBadge(text = "Load error: $it", tint = glass.errorTint)
            }
        }
    }

    TelemetryCard(telemetry = telemetry, generatedAt = state.metrics?.generatedAt)
}

@Composable
private fun TelemetryCard(
    telemetry: List<OperationTelemetry>,
    generatedAt: String?,
) {
    val glass = LocalOneUiGlassColors.current
    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "Live Service Telemetry",
                    style = MaterialTheme.typography.titleMedium,
                    color = glass.textPrimary,
                )
                val totalCalls = telemetry.sumOf { it.count }
                GlassStatusBadge(text = "$totalCalls calls", tint = glass.infoTint)
            }
            generatedAt?.let {
                Text(
                    text = "Snapshot: $it",
                    style = MaterialTheme.typography.bodySmall,
                    color = glass.textMuted,
                )
            }
            GlassInsetDivider(startIndent = 0.dp)
            if (telemetry.isEmpty()) {
                Text(
                    text = "No operation metrics recorded yet. Run a quote or sync with the live backend.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = glass.textSecondary,
                )
            } else {
                val maxCount = telemetry.maxOf { it.count }.coerceAtLeast(1)
                telemetry.take(6).forEach { op ->
                    Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.ExtraSmall)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Text(
                                text = op.name,
                                style = MaterialTheme.typography.labelMedium,
                                color = glass.textPrimary,
                                modifier = Modifier.weight(1f),
                            )
                            Text(
                                text =
                                    if (op.meanMs > 0.0) {
                                        "${op.count}x • avg ${formatMs(op.meanMs)} • p95 ${formatMs(op.p95Ms)}"
                                    } else {
                                        "${op.count}x (${op.successRatePercent}% ok)"
                                    },
                                style = MaterialTheme.typography.bodySmall,
                                color = if (op.failures > 0) glass.warningTint else glass.textSecondary,
                            )
                        }
                        ProportionalBar(
                            fraction = (op.count.toFloat() / maxCount.toFloat()).coerceIn(0.05f, 1f),
                            barColor = if (op.failures > 0) glass.warningTint else glass.primaryAccent,
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun MlopsTab(
    state: AdminDashboardUiState,
    onUpdateTuning: (GridSearchConfigDTO) -> Unit,
    onTriggerRetrain: () -> Unit,
    onPollRetrainStatus: () -> Unit,
    onOpenGlossary: (String) -> Unit,
) {
    var kNeighborsInput by remember(state.tuning) { mutableStateOf(state.tuning.kNeighbors.joinToString(", ")) }
    var textWeight by remember(state.tuning) { mutableStateOf(state.tuning.textWeight.toString()) }
    var metadataWeight by remember(state.tuning) { mutableStateOf(state.tuning.metadataWeight.toString()) }
    var idwEpsilon by remember(state.tuning) { mutableStateOf(state.tuning.idwEpsilon.toString()) }
    var minimumPartitionSize by remember(state.tuning) { mutableStateOf(state.tuning.minimumPartitionSize.toString()) }
    var allowFallback by remember(state.tuning) { mutableStateOf(state.tuning.allowFallback) }
    var validationError by remember { mutableStateOf<String?>(null) }
    var confirmRetrain by remember { mutableStateOf(false) }
    val glass = LocalOneUiGlassColors.current

    val previewConfig =
        remember(kNeighborsInput, textWeight, metadataWeight, idwEpsilon, minimumPartitionSize, allowFallback, state.tuning) {
            GridSearchConfigDTO(
                kNeighbors = parseKNeighbors(kNeighborsInput).ifEmpty { state.tuning.kNeighbors },
                textWeight = textWeight.toFloatOrNull()?.coerceAtLeast(0f) ?: state.tuning.textWeight,
                metadataWeight = metadataWeight.toFloatOrNull()?.coerceAtLeast(0f) ?: state.tuning.metadataWeight,
                idwEpsilon = idwEpsilon.toFloatOrNull()?.takeIf { it > 0f } ?: state.tuning.idwEpsilon,
                minimumPartitionSize = minimumPartitionSize.toIntOrNull()?.coerceAtLeast(1) ?: state.tuning.minimumPartitionSize,
                allowFallback = allowFallback,
            )
        }
    val tuningInsight = remember(previewConfig) { AdminAnalytics.computeTuningInsight(previewConfig) }

    if (confirmRetrain) {
        GlassModalBottomSheet(
            onDismissRequest = { confirmRetrain = false },
            title = "Trigger model retraining?",
            actions = {
                GlassSecondaryButton(
                    text = "Keep Editing",
                    onClick = { confirmRetrain = false },
                    modifier = Modifier.weight(1f),
                )
                GlassPrimaryButton(
                    text = "Start Retrain",
                    onClick = {
                        confirmRetrain = false
                        onTriggerRetrain()
                    },
                    modifier = Modifier.weight(1f),
                )
            },
        ) {
            Text(
                text = "This starts a background retraining job using the latest verified listings and quote feedback.",
                style = MaterialTheme.typography.bodyLarge,
                color = glass.textSecondary,
            )
        }
    }

    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Tuning Strategy & Balance", style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
                GlassSecondaryButton(text = "Glossary", onClick = { onOpenGlossary("") })
            }
            Text(
                text = tuningInsight.summary,
                style = MaterialTheme.typography.bodyMedium,
                color = glass.textSecondary,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "Text ${tuningInsight.textSharePercent}%",
                    style = MaterialTheme.typography.labelMedium,
                    color = glass.primaryAccent,
                )
                Text(
                    text = "Metadata ${tuningInsight.metadataSharePercent}%",
                    style = MaterialTheme.typography.labelMedium,
                    color = glass.secondaryAccent,
                )
            }
            ProportionalBar(
                fraction = (tuningInsight.textSharePercent / 100f).coerceIn(0.05f, 0.95f),
                barColor = glass.primaryAccent,
                trackColor = glass.secondaryAccent.copy(alpha = 0.35f),
            )
            if (tuningInsight.minK != null && tuningInsight.maxK != null) {
                Text(
                    text = "k-NN sweep: min k=${tuningInsight.minK} (niche-sensitive) → max k=${tuningInsight.maxK} (outlier-smoothed)",
                    style = MaterialTheme.typography.bodySmall,
                    color = glass.textMuted,
                )
            }
            GlassInsetDivider(startIndent = 0.dp)
            Text("Quick Presets", style = MaterialTheme.typography.labelMedium, color = glass.textMuted)
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(OneUiSpacing.Small),
                verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small),
            ) {
                GlassSecondaryButton(
                    text = "Balanced (1.0 / 1.0)",
                    onClick = {
                        textWeight = "1.0"
                        metadataWeight = "1.0"
                    },
                )
                GlassSecondaryButton(
                    text = "Text-Focused (1.5 / 0.5)",
                    onClick = {
                        textWeight = "1.5"
                        metadataWeight = "0.5"
                    },
                )
                GlassSecondaryButton(
                    text = "Context-Focused (0.5 / 1.5)",
                    onClick = {
                        textWeight = "0.5"
                        metadataWeight = "1.5"
                    },
                )
                GlassSecondaryButton(
                    text = "Reset Defaults",
                    onClick = {
                        val defaults = GridSearchConfigDTO()
                        kNeighborsInput = defaults.kNeighbors.joinToString(", ")
                        textWeight = defaults.textWeight.toString()
                        metadataWeight = defaults.metadataWeight.toString()
                        idwEpsilon = defaults.idwEpsilon.toString()
                        minimumPartitionSize = defaults.minimumPartitionSize.toString()
                        allowFallback = defaults.allowFallback
                        validationError = null
                    },
                )
            }
        }
    }

    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Medium)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Grid Search Hyperparameters", style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
                IconButton(onClick = { onOpenGlossary("Hyperparameter") }) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.HelpOutline,
                        contentDescription = "Hyperparameter Glossary",
                        tint = glass.textSecondary,
                    )
                }
            }
            GlassTextField(
                value = kNeighborsInput,
                onValueChange = { kNeighborsInput = it },
                label = "kNeighbors (comma-separated)",
                supportingText =
                    "1–20 unique peer counts (each 1–500) tested in grid search. " +
                        "Lower k fits niches; higher k smooths outliers.",
                singleLine = true,
            )
            GlassTextField(
                value = textWeight,
                onValueChange = { textWeight = it },
                label = "Text weight",
                supportingText =
                    "SBERT description similarity weight (0.0–4.0). " +
                        "Raise when skill & deliverable wording matters most.",
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                singleLine = true,
            )
            GlassTextField(
                value = metadataWeight,
                onValueChange = { metadataWeight = it },
                label = "Metadata weight",
                supportingText =
                    "Structured feature weight (0.0–4.0) for industry, corridor & saturation. " +
                        "Raise for market-driven pricing.",
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                singleLine = true,
            )
            GlassTextField(
                value = idwEpsilon,
                onValueChange = { idwEpsilon = it },
                label = "IDW epsilon",
                supportingText =
                    "Distance floor (0 < eps ≤ 1.0, default 1e-9). " +
                        "Prevents divide-by-zero; larger values soften exact-match dominance.",
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                singleLine = true,
            )
            GlassTextField(
                value = minimumPartitionSize,
                onValueChange = { minimumPartitionSize = it },
                label = "Minimum partition size",
                supportingText = "Minimum mentors required in an industry partition (1–10,000) before running local KNN.",
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                singleLine = true,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "Allow partition fallback",
                        color = glass.textPrimary,
                        style = MaterialTheme.typography.bodyLarge,
                    )
                    Text(
                        text = "Fall back to global corpus when an industry partition has fewer than minimumPartitionSize mentors.",
                        color = glass.textMuted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                GlassSwitch(checked = allowFallback, onCheckedChange = { allowFallback = it })
            }
            validationError?.let {
                GlassStatusBadge(text = it, tint = glass.errorTint)
            }
            GlassPrimaryButton(
                text = "Save Tuning",
                onClick = {
                    val parsedK = parseKNeighbors(kNeighborsInput)
                    val tw = textWeight.toFloatOrNull()
                    val mw = metadataWeight.toFloatOrNull()
                    val eps = idwEpsilon.toFloatOrNull()
                    val minPart = minimumPartitionSize.toIntOrNull()
                    when {
                        parsedK.isEmpty() || parsedK.size > 20 ->
                            validationError = "Enter 1–20 unique integers in 1..500 (e.g. 1, 3, 5, 7, 10)."
                        tw == null || tw < 0f || tw > 4f ->
                            validationError = "Text weight must be between 0.0 and 4.0."
                        mw == null || mw < 0f || mw > 4f ->
                            validationError = "Metadata weight must be between 0.0 and 4.0."
                        tw == 0f && mw == 0f ->
                            validationError = "Text weight and metadata weight cannot both be 0."
                        eps == null || eps <= 0f || eps > 1f ->
                            validationError = "IDW epsilon must be > 0 and ≤ 1.0 (e.g. 1e-9)."
                        minPart == null || minPart < 1 || minPart > 10_000 ->
                            validationError = "Minimum partition size must be an integer in 1..10,000."
                        else -> {
                            validationError = null
                            onUpdateTuning(
                                state.tuning.copy(
                                    kNeighbors = parsedK,
                                    textWeight = tw,
                                    metadataWeight = mw,
                                    idwEpsilon = eps,
                                    minimumPartitionSize = minPart,
                                    allowFallback = allowFallback,
                                ),
                            )
                        }
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }

    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Medium)) {
            Text("Model Retraining", style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
            Text(
                text = "Rebuilds the normalized feature matrix and saves a new artifact version on the live backend.",
                style = MaterialTheme.typography.bodySmall,
                color = glass.textMuted,
            )
            state.retrainStatus?.let { status ->
                val tint =
                    when {
                        status.error != null || status.status.equals("failed", ignoreCase = true) -> glass.errorTint
                        status.status.equals("succeeded", ignoreCase = true) ||
                            status.status.equals("completed", ignoreCase = true) -> glass.successTint
                        else -> glass.infoTint
                    }
                GlassStatusBadge(text = "Job ${status.jobId}: ${status.status}", tint = tint)
                status.artifactVersion?.let { ver -> Text("Artifact: $ver", color = glass.textSecondary) }
                status.error?.let { err -> GlassStatusBadge(text = "Error: $err", tint = glass.errorTint) }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
                GlassPrimaryButton(
                    text = "Trigger Retrain",
                    onClick = { confirmRetrain = true },
                    modifier = Modifier.weight(1f),
                )
                GlassSecondaryButton(
                    text = "Poll Status",
                    onClick = onPollRetrainStatus,
                    enabled = !state.retrainStatus?.jobId.isNullOrBlank(),
                    modifier = Modifier.weight(1f),
                )
            }
        }
    }
}

@Composable
private fun DriftTab(state: AdminDashboardUiState) {
    val glass = LocalOneUiGlassColors.current
    val industryShares = remember(state.drift) { AdminAnalytics.computeDistributionShares(state.drift?.byIndustry) }
    val corridorShares = remember(state.drift) { AdminAnalytics.computeDistributionShares(state.drift?.byCorridor) }
    val feedbackAnalytics =
        remember(state.feedback, state.history) {
            AdminAnalytics.computeFeedbackAnalytics(state.feedback, state.history)
        }

    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Text("Distribution Drift Summary", style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
            GlassInsetDivider(startIndent = 0.dp)
            Text("Total Transactions: ${state.drift?.totalTransactions ?: 0}", color = glass.textSecondary)
            Text(
                text = "Avg Quoted Rate: ${state.drift?.averageFinalRate ?: 0f} KES/hour",
                color = glass.textSecondary,
            )
            if (industryShares.isNotEmpty()) {
                Spacer(modifier = Modifier.height(OneUiSpacing.ExtraSmall))
                Text("By Industry Share", style = MaterialTheme.typography.labelMedium, color = glass.textPrimary)
                DistributionShareList(shares = industryShares, barColor = glass.primaryAccent)
            }
            if (corridorShares.isNotEmpty()) {
                Spacer(modifier = Modifier.height(OneUiSpacing.ExtraSmall))
                Text("By Bilateral Corridor Share", style = MaterialTheme.typography.labelMedium, color = glass.textPrimary)
                DistributionShareList(shares = corridorShares, barColor = glass.secondaryAccent)
            }
        }
    }

    if (state.feedback.isEmpty()) {
        OneUiEmptyStateCard(
            icon = Icons.Filled.Analytics,
            title = "No quote feedback yet",
            description = "Mentor feedback on accepted, booked, adjusted, or declined quotes will appear here.",
        )
    } else {
        FeedbackAnalyticsCard(analytics = feedbackAnalytics)
        GlassCard(modifier = Modifier.fillMaxWidth()) {
            Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
                Text(
                    text = "Quote Outcome Feedback (${state.feedback.size})",
                    style = MaterialTheme.typography.titleMedium,
                    color = glass.textPrimary,
                )
                GlassInsetDivider(startIndent = 0.dp)
                state.feedback.forEach { item ->
                    Text(
                        text = "${item.transactionId}: ${item.outcome} (${item.actualRate ?: "-"} KES)",
                        color = glass.textSecondary,
                    )
                }
            }
        }
    }
}

@Composable
private fun FeedbackAnalyticsCard(analytics: FeedbackAnalytics) {
    val glass = LocalOneUiGlassColors.current
    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Quote Outcome Analytics", style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
                GlassStatusBadge(
                    text = "${analytics.conversionPercent}% accepted/booked",
                    tint = if (analytics.conversionPercent >= 65) glass.successTint else glass.warningTint,
                )
            }
            GlassInsetDivider(startIndent = 0.dp)
            analytics.averageActualRate?.let { avgActual ->
                Text(
                    text = "Avg Actual Rate: ${avgActual.roundToInt()} KES/hour",
                    color = glass.textSecondary,
                )
            }
            analytics.averageRateDelta?.let { delta ->
                val sign = if (delta >= 0f) "+" else ""
                Text(
                    text = "Avg Actual vs Quoted Delta: $sign${delta.roundToInt()} KES/hour",
                    color = if (kotlin.math.abs(delta) > 300f) glass.warningTint else glass.textSecondary,
                )
            }
            val outcomes =
                listOf(
                    Triple("Accepted", analytics.acceptedCount, glass.successTint),
                    Triple("Booked", analytics.bookedCount, glass.primaryAccent),
                    Triple("Adjusted", analytics.adjustedCount, glass.warningTint),
                    Triple("Declined", analytics.declinedCount, glass.errorTint),
                )
            val total = analytics.totalCount.coerceAtLeast(1)
            outcomes.forEach { (label, count, color) ->
                val fraction = (count.toFloat() / total.toFloat()).coerceIn(0f, 1f)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Text(label, style = MaterialTheme.typography.bodySmall, color = glass.textPrimary)
                    Text(
                        text = "$count (${(fraction * 100f).roundToInt()}%)",
                        style = MaterialTheme.typography.bodySmall,
                        color = glass.textSecondary,
                    )
                }
                ProportionalBar(fraction = fraction.coerceAtLeast(if (count > 0) 0.04f else 0f), barColor = color)
            }
        }
    }
}

@Composable
private fun DistributionShareList(
    shares: List<DistributionShare>,
    barColor: Color,
) {
    val glass = LocalOneUiGlassColors.current
    shares.forEach { share ->
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.ExtraSmall)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(share.label, style = MaterialTheme.typography.bodySmall, color = glass.textPrimary)
                Text(
                    text = "${share.count} (${share.percent}%)",
                    style = MaterialTheme.typography.bodySmall,
                    color = glass.textSecondary,
                )
            }
            ProportionalBar(fraction = share.fraction.coerceAtLeast(0.04f), barColor = barColor)
        }
    }
}

@Composable
private fun InsightsCard(
    title: String,
    insights: List<AdminInsight>,
) {
    val glass = LocalOneUiGlassColors.current
    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Text(title, style = MaterialTheme.typography.titleMedium, color = glass.textPrimary)
            GlassInsetDivider(startIndent = 0.dp)
            insights.forEach { insight ->
                val tint =
                    when (insight.severity) {
                        InsightSeverity.POSITIVE -> glass.successTint
                        InsightSeverity.WARNING -> glass.warningTint
                        InsightSeverity.INFO -> glass.infoTint
                    }
                GlassStatusBadge(text = insight.title, tint = tint)
                Text(
                    text = insight.detail,
                    style = MaterialTheme.typography.bodySmall,
                    color = glass.textSecondary,
                )
            }
        }
    }
}

@Composable
private fun ProportionalBar(
    fraction: Float,
    barColor: Color,
    trackColor: Color? = null,
) {
    Box(
        modifier =
            Modifier
                .fillMaxWidth()
                .height(8.dp)
                .recessedGlassWell(shape = CircleShape)
                .let { mod ->
                    if (trackColor != null) mod.background(trackColor, CircleShape) else mod
                },
    ) {
        if (fraction > 0f) {
            Box(
                modifier =
                    Modifier
                        .fillMaxWidth(fraction.coerceIn(0f, 1f))
                        .fillMaxHeight()
                        .clip(CircleShape)
                        .background(barColor),
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ProfilesTab(
    state: AdminDashboardUiState,
    onSeedPlatformMentors: () -> Unit,
    onDeleteProfile: (String) -> Unit,
) {
    var confirmSeed by remember { mutableStateOf(false) }
    var profilePendingDelete by remember { mutableStateOf<AdminProfileDTO?>(null) }
    var searchQuery by remember { mutableStateOf("") }
    val glass = LocalOneUiGlassColors.current

    if (confirmSeed) {
        GlassModalBottomSheet(
            onDismissRequest = { confirmSeed = false },
            title = "Seed platform mentors?",
            actions = {
                GlassSecondaryButton(
                    text = "Keep Editing",
                    onClick = { confirmSeed = false },
                    modifier = Modifier.weight(1f),
                )
                GlassPrimaryButton(
                    text = "Seed Mentors",
                    onClick = {
                        confirmSeed = false
                        onSeedPlatformMentors()
                    },
                    modifier = Modifier.weight(1f),
                )
            },
        ) {
            Text(
                text = "This imports baseline mentor profiles from the verified corpus so pricing has immediate peer coverage.",
                style = MaterialTheme.typography.bodyLarge,
                color = glass.textSecondary,
            )
        }
    }

    profilePendingDelete?.let { target ->
        GlassModalBottomSheet(
            onDismissRequest = { profilePendingDelete = null },
            title = "Delete mentor profile?",
            actions = {
                GlassSecondaryButton(
                    text = "Cancel",
                    onClick = { profilePendingDelete = null },
                    modifier = Modifier.weight(1f),
                )
                GlassPrimaryButton(
                    text = "Delete Profile",
                    onClick = {
                        val id = target.profileId
                        profilePendingDelete = null
                        onDeleteProfile(id)
                    },
                    modifier = Modifier.weight(1f),
                )
            },
        ) {
            Text(
                text = "Remove ${target.fullName} (${target.profileId}) from the repository?",
                style = MaterialTheme.typography.bodyLarge,
                color = glass.textSecondary,
            )
        }
    }

    GlassPrimaryButton(
        text = "Seed Platform Mentors",
        onClick = { confirmSeed = true },
        modifier = Modifier.fillMaxWidth(),
    )
    GlassTextField(
        value = searchQuery,
        onValueChange = { searchQuery = it },
        label = "Filter profiles by name, ID, or country",
        leadingIcon = {
            Icon(
                imageVector = Icons.Filled.Search,
                contentDescription = null,
                tint = glass.textSecondary,
            )
        },
        singleLine = true,
    )
    val filteredProfiles =
        state.profiles.filter { profile ->
            val q = searchQuery.trim()
            q.isBlank() ||
                profile.fullName.contains(q, ignoreCase = true) ||
                profile.profileId.contains(q, ignoreCase = true) ||
                profile.countryCode.contains(q, ignoreCase = true)
        }
    if (filteredProfiles.isEmpty()) {
        OneUiEmptyStateCard(
            icon = Icons.Filled.Group,
            title = "No matching mentor profiles",
            description = "Try clearing your search filter or seed platform mentors to populate the directory.",
        )
    } else {
        GlassCard(modifier = Modifier.fillMaxWidth()) {
            Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
                Text(
                    text = "Mentor Profiles (${filteredProfiles.size})",
                    style = MaterialTheme.typography.titleMedium,
                    color = glass.textPrimary,
                )
                GlassInsetDivider(startIndent = 0.dp)
                filteredProfiles.forEach { profile ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "${profile.fullName} (${profile.profileId}) — ${profile.countryCode}",
                            color = glass.textSecondary,
                            modifier = Modifier.weight(1f),
                        )
                        IconButton(onClick = { profilePendingDelete = profile }) {
                            Icon(
                                imageVector = Icons.Filled.DeleteOutline,
                                contentDescription = "Delete ${profile.fullName}",
                                tint = glass.textMuted,
                            )
                        }
                    }
                }
            }
        }
    }
    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small)) {
            Text(
                text = "Recent Quote Audits (${state.history.size})",
                style = MaterialTheme.typography.titleMedium,
                color = glass.textPrimary,
            )
            GlassInsetDivider(startIndent = 0.dp)
            state.history.forEach { tx ->
                Text(
                    text = "${tx.transactionId}: ${tx.selectedIndustry ?: "-"} (${tx.finalQuotedRate ?: 0f} KES)",
                    color = glass.textSecondary,
                )
            }
        }
    }
}

private fun parseKNeighbors(input: String): List<Int> =
    input
        .split(",")
        .mapNotNull { it.trim().toIntOrNull() }
        .filter { it in 1..500 }
        .distinct()
        .sorted()

private fun formatMs(ms: Double): String = String.format(Locale.US, "%.1f ms", ms)
