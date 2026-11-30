package dev.tyejaedon.pricing.admin.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.tyejaedon.pricing.designsystem.GlassCard
import dev.tyejaedon.pricing.designsystem.GlassInsetDivider
import dev.tyejaedon.pricing.designsystem.GlassModalBottomSheet
import dev.tyejaedon.pricing.designsystem.GlassSecondaryButton
import dev.tyejaedon.pricing.designsystem.GlassStatusBadge
import dev.tyejaedon.pricing.designsystem.GlassTextField
import dev.tyejaedon.pricing.designsystem.LocalOneUiGlassColors
import dev.tyejaedon.pricing.designsystem.OneUiSpacing

data class GlossaryEntry(
    val term: String,
    val category: String,
    val summary: String,
    val operationalImpact: String,
)

val AdminGlossaryEntries =
    listOf(
        GlossaryEntry(
            term = "kNeighbors (k-NN)",
            category = "Hyperparameter",
            summary = "Candidate peer counts evaluated during Leave-One-Out / Grid Search optimization.",
            operationalImpact = "Smaller k (1–3) tracks close niche peers tightly; larger k (7–15) smooths rate outliers.",
        ),
        GlossaryEntry(
            term = "Text Weight (SBERT)",
            category = "Hyperparameter",
            summary = "Multiplier on cosine distance from Sentence-BERT embeddings of the service description.",
            operationalImpact = "Increase when skill keywords and deliverable wording should dominate peer matching.",
        ),
        GlossaryEntry(
            term = "Metadata Weight",
            category = "Hyperparameter",
            summary = "Multiplier on structured features: industry partition, bilateral corridor, and market saturation.",
            operationalImpact = "Increase when country corridor and niche competitiveness matter more than prose.",
        ),
        GlossaryEntry(
            term = "IDW Epsilon",
            category = "Hyperparameter",
            summary = "Small positive floor added to peer distances in Inverse-Distance Weighting (default 1e-9).",
            operationalImpact = "Prevents division by zero on exact matches; larger values soften single-peer dominance.",
        ),
        GlossaryEntry(
            term = "Minimum Partition Size",
            category = "Hyperparameter",
            summary = "Minimum mentor profiles required in an industry partition before running KNN locally.",
            operationalImpact = "Higher thresholds prevent noisy quotes in sparse industries when fallback is enabled.",
        ),
        GlossaryEntry(
            term = "Partition Fallback",
            category = "Hyperparameter",
            summary = "Allows the engine to fall back to the global mentor corpus when an industry partition is too small.",
            operationalImpact = "Disable only if strict industry isolation is required even at the cost of 422/empty results.",
        ),
        GlossaryEntry(
            term = "Artifact Version",
            category = "MLOps",
            summary = "Content-hashed identifier of the currently loaded model bundle and normalized feature matrix.",
            operationalImpact = "Updates after a successful retrain job; used to verify live inference parity.",
        ),
        GlossaryEntry(
            term = "Distribution Drift",
            category = "Analytics",
            summary = "Shifts in incoming quote volume across industries, corridors, and quoted hourly rates.",
            operationalImpact = "Concentrated shifts or rising adjustment rates signal it is time to retrain or re-tune.",
        ),
        GlossaryEntry(
            term = "Bilateral Corridor",
            category = "Pricing",
            summary = "Origin-to-client country pair (e.g., KE->US) used to calibrate purchasing-power and M-Pesa fees.",
            operationalImpact = "Corridor skew affects average quoted rates and informs regional mentor seeding.",
        ),
        GlossaryEntry(
            term = "Quote Outcome Feedback",
            category = "Analytics",
            summary = "Mentor-reported outcome (Accepted, Booked, Adjusted, Declined) and actual negotiated rate.",
            operationalImpact = "High Adjusted/Declined shares indicate model bias; feeding them back improves retraining.",
        ),
    )

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AdminGlossaryBottomSheet(
    onDismissRequest: () -> Unit,
    initialQuery: String = "",
) {
    var query by remember(initialQuery) { mutableStateOf(initialQuery) }
    val glass = LocalOneUiGlassColors.current
    val filtered =
        remember(query) {
            val q = query.trim()
            if (q.isBlank()) {
                AdminGlossaryEntries
            } else {
                AdminGlossaryEntries.filter {
                    it.term.contains(q, ignoreCase = true) ||
                        it.category.contains(q, ignoreCase = true) ||
                        it.summary.contains(q, ignoreCase = true) ||
                        it.operationalImpact.contains(q, ignoreCase = true)
                }
            }
        }

    GlassModalBottomSheet(
        onDismissRequest = onDismissRequest,
        title = "MLOps & Pricing Glossary",
        actions = {
            GlassSecondaryButton(
                text = "Close",
                onClick = onDismissRequest,
                modifier = Modifier.fillMaxWidth(),
            )
        },
    ) {
        GlassTextField(
            value = query,
            onValueChange = { query = it },
            label = "Search terms (e.g. IDW, kNeighbors, Drift)",
            leadingIcon = {
                Icon(
                    imageVector = Icons.Filled.Search,
                    contentDescription = null,
                    tint = glass.textSecondary,
                )
            },
            singleLine = true,
        )
        Column(
            modifier =
                Modifier
                    .fillMaxWidth()
                    .heightIn(max = 420.dp)
                    .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(OneUiSpacing.Small),
        ) {
            if (filtered.isEmpty()) {
                Text(
                    text = "No matching glossary terms for \"$query\".",
                    style = MaterialTheme.typography.bodyMedium,
                    color = glass.textSecondary,
                )
            } else {
                filtered.forEach { entry ->
                    GlassCard(modifier = Modifier.fillMaxWidth()) {
                        Column(verticalArrangement = Arrangement.spacedBy(OneUiSpacing.ExtraSmall)) {
                            GlassStatusBadge(text = entry.category, tint = glass.primaryAccent)
                            Text(
                                text = entry.term,
                                style = MaterialTheme.typography.titleMedium,
                                color = glass.textPrimary,
                            )
                            Text(
                                text = entry.summary,
                                style = MaterialTheme.typography.bodyMedium,
                                color = glass.textSecondary,
                            )
                            GlassInsetDivider(startIndent = 0.dp)
                            Text(
                                text = "Impact: ${entry.operationalImpact}",
                                style = MaterialTheme.typography.bodySmall,
                                color = glass.textMuted,
                            )
                        }
                    }
                }
            }
        }
    }
}
