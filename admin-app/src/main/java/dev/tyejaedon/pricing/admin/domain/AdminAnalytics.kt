package dev.tyejaedon.pricing.admin.domain

import dev.tyejaedon.pricing.admin.data.network.dto.ArtifactStatusDTO
import dev.tyejaedon.pricing.admin.data.network.dto.DriftSummaryDTO
import dev.tyejaedon.pricing.admin.data.network.dto.GridSearchConfigDTO
import dev.tyejaedon.pricing.admin.data.network.dto.HealthStatusDTO
import dev.tyejaedon.pricing.admin.data.network.dto.QuoteFeedbackRecordDTO
import dev.tyejaedon.pricing.admin.data.network.dto.TransactionAuditDTO
import kotlin.math.roundToInt

data class OperationTelemetry(
    val name: String,
    val count: Int,
    val failures: Int,
    val meanMs: Double,
    val p95Ms: Double,
    val maxMs: Double,
) {
    val successRatePercent: Int
        get() = if (count <= 0) 100 else (((count - failures).coerceAtLeast(0).toDouble() / count) * 100.0).roundToInt()
}

data class DistributionShare(
    val label: String,
    val count: Int,
    val fraction: Float,
    val percent: Int,
)

data class FeedbackAnalytics(
    val totalCount: Int,
    val acceptedCount: Int,
    val bookedCount: Int,
    val adjustedCount: Int,
    val declinedCount: Int,
    val conversionPercent: Int,
    val adjustmentPercent: Int,
    val averageActualRate: Float?,
    val averageRateDelta: Float?,
)

data class TuningInsight(
    val textSharePercent: Int,
    val metadataSharePercent: Int,
    val minK: Int?,
    val maxK: Int?,
    val summary: String,
)

enum class InsightSeverity {
    INFO,
    POSITIVE,
    WARNING,
}

data class AdminInsight(
    val title: String,
    val detail: String,
    val severity: InsightSeverity,
)

object AdminAnalytics {
    /**
     * Parses both the live backend `MetricsRegistry.snapshot()` shape (`operations` -> nested stats)
     * and flat key-value counters used in offline/demo fixtures.
     */
    fun parseOperationTelemetry(metrics: Map<String, Any>?): List<OperationTelemetry> {
        if (metrics.isNullOrEmpty()) return emptyList()

        val operationsObj = metrics["operations"] as? Map<*, *>
        if (operationsObj != null) {
            return operationsObj.entries
                .mapNotNull { (key, value) ->
                    val name = key?.toString()?.takeIf { it.isNotBlank() } ?: return@mapNotNull null
                    val stats = value as? Map<*, *> ?: return@mapNotNull null
                    OperationTelemetry(
                        name = name,
                        count = (stats["count"] as? Number)?.toInt() ?: 0,
                        failures = (stats["failures"] as? Number)?.toInt() ?: 0,
                        meanMs = (stats["mean_ms"] as? Number)?.toDouble() ?: 0.0,
                        p95Ms = (stats["p95_ms"] as? Number)?.toDouble() ?: 0.0,
                        maxMs = (stats["max_ms"] as? Number)?.toDouble() ?: 0.0,
                    )
                }.sortedByDescending { it.count }
        }

        return metrics.entries
            .mapNotNull { (key, value) ->
                val num = value as? Number ?: return@mapNotNull null
                OperationTelemetry(
                    name = key.removeSuffix(".count"),
                    count = num.toInt(),
                    failures = 0,
                    meanMs = 0.0,
                    p95Ms = 0.0,
                    maxMs = 0.0,
                )
            }.sortedByDescending { it.count }
    }

    fun computeDistributionShares(counts: Map<String, Int>?): List<DistributionShare> {
        if (counts.isNullOrEmpty()) return emptyList()
        val total = counts.values.sum().coerceAtLeast(1)
        return counts.entries
            .sortedByDescending { it.value }
            .map { (label, count) ->
                val fraction = (count.toFloat() / total.toFloat()).coerceIn(0f, 1f)
                DistributionShare(
                    label = label,
                    count = count,
                    fraction = fraction,
                    percent = (fraction * 100f).roundToInt(),
                )
            }
    }

    fun computeFeedbackAnalytics(
        feedback: List<QuoteFeedbackRecordDTO>,
        history: List<TransactionAuditDTO> = emptyList(),
    ): FeedbackAnalytics {
        if (feedback.isEmpty()) {
            return FeedbackAnalytics(
                totalCount = 0,
                acceptedCount = 0,
                bookedCount = 0,
                adjustedCount = 0,
                declinedCount = 0,
                conversionPercent = 0,
                adjustmentPercent = 0,
                averageActualRate = null,
                averageRateDelta = null,
            )
        }
        val accepted = feedback.count { it.outcome.equals("accepted", ignoreCase = true) }
        val booked = feedback.count { it.outcome.equals("booked", ignoreCase = true) }
        val adjusted = feedback.count { it.outcome.equals("adjusted", ignoreCase = true) }
        val declined = feedback.count { it.outcome.equals("declined", ignoreCase = true) }
        val total = feedback.size
        val conversionPercent = (((accepted + booked).toFloat() / total.toFloat()) * 100f).roundToInt()
        val adjustmentPercent = ((adjusted.toFloat() / total.toFloat()) * 100f).roundToInt()

        val actualRates = feedback.mapNotNull { it.actualRate }
        val avgActual = if (actualRates.isNotEmpty()) actualRates.average().toFloat() else null

        val quotedByTx = history.associate { it.transactionId to it.finalQuotedRate }
        val deltas =
            feedback.mapNotNull { record ->
                val actual = record.actualRate ?: return@mapNotNull null
                val quoted = quotedByTx[record.transactionId] ?: return@mapNotNull null
                actual - quoted
            }
        val avgDelta = if (deltas.isNotEmpty()) deltas.average().toFloat() else null

        return FeedbackAnalytics(
            totalCount = total,
            acceptedCount = accepted,
            bookedCount = booked,
            adjustedCount = adjusted,
            declinedCount = declined,
            conversionPercent = conversionPercent,
            adjustmentPercent = adjustmentPercent,
            averageActualRate = avgActual,
            averageRateDelta = avgDelta,
        )
    }

    fun computeTuningInsight(tuning: GridSearchConfigDTO): TuningInsight {
        val tw = tuning.textWeight.coerceAtLeast(0f)
        val mw = tuning.metadataWeight.coerceAtLeast(0f)
        val totalWeight = tw + mw
        val textPct = if (totalWeight > 0f) ((tw / totalWeight) * 100f).roundToInt() else 50
        val metaPct = 100 - textPct
        val minK = tuning.kNeighbors.minOrNull()
        val maxK = tuning.kNeighbors.maxOrNull()

        val summary =
            when {
                textPct >= 65 ->
                    "Semantic-first: prioritizes skill & deliverable similarity ($textPct% text / $metaPct% metadata)."
                metaPct >= 65 ->
                    "Context-first: prioritizes industry, corridor & saturation ($textPct% text / $metaPct% metadata)."
                else ->
                    "Balanced blend: weighs description semantics ($textPct%) and market metadata ($metaPct%) evenly."
            }

        return TuningInsight(
            textSharePercent = textPct,
            metadataSharePercent = metaPct,
            minK = minK,
            maxK = maxK,
            summary = summary,
        )
    }

    fun buildActionableInsights(
        health: HealthStatusDTO?,
        artifacts: ArtifactStatusDTO?,
        drift: DriftSummaryDTO?,
        feedbackAnalytics: FeedbackAnalytics,
        telemetry: List<OperationTelemetry>,
    ): List<AdminInsight> {
        val insights = mutableListOf<AdminInsight>()

        if (health?.modelsLoaded == false || artifacts?.modelsLoaded == false) {
            insights +=
                AdminInsight(
                    title = "Model artifacts not loaded",
                    detail = artifacts?.loadError ?: "Inference is unavailable until model artifacts finish loading.",
                    severity = InsightSeverity.WARNING,
                )
        } else if (artifacts?.validationStatus.equals("passed", ignoreCase = true)) {
            insights +=
                AdminInsight(
                    title = "Artifact validation healthy",
                    detail = "Active bundle ${artifacts?.artifactVersion ?: "unknown"} passed integrity checks.",
                    severity = InsightSeverity.POSITIVE,
                )
        }

        val totalFailures = telemetry.sumOf { it.failures }
        val totalRequests = telemetry.sumOf { it.count }
        if (totalFailures > 0 && totalRequests > 0) {
            val failPct = ((totalFailures.toFloat() / totalRequests.toFloat()) * 100f).roundToInt()
            insights +=
                AdminInsight(
                    title = "Elevated operation failures ($failPct%)",
                    detail = "$totalFailures of $totalRequests tracked operations failed. Inspect slowest or failing routes.",
                    severity = InsightSeverity.WARNING,
                )
        }

        if (feedbackAnalytics.totalCount >= 3) {
            val frictionCount = feedbackAnalytics.adjustedCount + feedbackAnalytics.declinedCount
            val frictionPct = ((frictionCount.toFloat() / feedbackAnalytics.totalCount.toFloat()) * 100f).roundToInt()
            if (frictionPct >= 35) {
                insights +=
                    AdminInsight(
                        title = "Quote friction detected ($frictionPct% adjusted/declined)",
                        detail = "Consider adjusting text/metadata weights or triggering model retraining with recent feedback.",
                        severity = InsightSeverity.WARNING,
                    )
            } else {
                val positiveCount = feedbackAnalytics.acceptedCount + feedbackAnalytics.bookedCount
                insights +=
                    AdminInsight(
                        title = "Strong quote acceptance (${feedbackAnalytics.conversionPercent}%)",
                        detail = "$positiveCount of ${feedbackAnalytics.totalCount} quotes were accepted or booked.",
                        severity = InsightSeverity.POSITIVE,
                    )
            }
        }

        val topIndustry = computeDistributionShares(drift?.byIndustry).firstOrNull()
        val topCorridor = computeDistributionShares(drift?.byCorridor).firstOrNull()
        if (topIndustry != null && topCorridor != null) {
            insights +=
                AdminInsight(
                    title = "Dominant traffic segment",
                    detail =
                        "${topIndustry.label} (${topIndustry.percent}% of quotes) and " +
                            "${topCorridor.label} (${topCorridor.percent}%) lead volume.",
                    severity = InsightSeverity.INFO,
                )
        }

        return insights
    }
}
