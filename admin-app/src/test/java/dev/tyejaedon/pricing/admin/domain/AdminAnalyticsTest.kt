package dev.tyejaedon.pricing.admin.domain

import com.google.common.truth.Truth.assertThat
import dev.tyejaedon.pricing.admin.data.network.dto.ArtifactStatusDTO
import dev.tyejaedon.pricing.admin.data.network.dto.DriftSummaryDTO
import dev.tyejaedon.pricing.admin.data.network.dto.GridSearchConfigDTO
import dev.tyejaedon.pricing.admin.data.network.dto.HealthStatusDTO
import dev.tyejaedon.pricing.admin.data.network.dto.QuoteFeedbackRecordDTO
import dev.tyejaedon.pricing.admin.data.network.dto.TransactionAuditDTO
import org.junit.Test

class AdminAnalyticsTest {
    @Test
    fun `parseOperationTelemetry handles live backend operations snapshot`() {
        val metrics =
            mapOf<String, Any>(
                "generated_at" to "2026-11-30T08:00:00Z",
                "operations" to
                    mapOf(
                        "inference.optimize_price" to
                            mapOf(
                                "count" to 25,
                                "failures" to 1,
                                "mean_ms" to 14.5,
                                "p95_ms" to 31.2,
                                "max_ms" to 45.0,
                            ),
                        "database.list_profiles" to
                            mapOf(
                                "count" to 10,
                                "failures" to 0,
                                "mean_ms" to 3.2,
                                "p95_ms" to 5.1,
                                "max_ms" to 7.0,
                            ),
                    ),
            )

        val result = AdminAnalytics.parseOperationTelemetry(metrics)

        assertThat(result).hasSize(2)
        assertThat(result.first().name).isEqualTo("inference.optimize_price")
        assertThat(result.first().count).isEqualTo(25)
        assertThat(result.first().failures).isEqualTo(1)
        assertThat(result.first().successRatePercent).isEqualTo(96)
        assertThat(result.first().p95Ms).isWithin(0.01).of(31.2)
    }

    @Test
    fun `parseOperationTelemetry handles flat demo counters`() {
        val result = AdminAnalytics.parseOperationTelemetry(mapOf("inference.optimize_price.count" to 42))

        assertThat(result).hasSize(1)
        assertThat(result.first().name).isEqualTo("inference.optimize_price")
        assertThat(result.first().count).isEqualTo(42)
    }

    @Test
    fun `computeFeedbackAnalytics computes conversion and rate delta`() {
        val feedback =
            listOf(
                QuoteFeedbackRecordDTO("f1", "tx1", outcome = "accepted", actualRate = 2500f),
                QuoteFeedbackRecordDTO("f2", "tx2", outcome = "booked", actualRate = 3000f),
                QuoteFeedbackRecordDTO("f3", "tx3", outcome = "adjusted", actualRate = 2200f),
                QuoteFeedbackRecordDTO("f4", "tx4", outcome = "declined", actualRate = null),
            )
        val history =
            listOf(
                TransactionAuditDTO("tx1", finalQuotedRate = 2400f),
                TransactionAuditDTO("tx2", finalQuotedRate = 3000f),
                TransactionAuditDTO("tx3", finalQuotedRate = 2500f),
            )

        val analytics = AdminAnalytics.computeFeedbackAnalytics(feedback, history)

        assertThat(analytics.totalCount).isEqualTo(4)
        assertThat(analytics.conversionPercent).isEqualTo(50)
        assertThat(analytics.adjustmentPercent).isEqualTo(25)
        // Deltas: +100, 0, -300 -> average = -200/3 = -66.67
        assertThat(analytics.averageRateDelta).isWithin(0.1f).of(-66.67f)
    }

    @Test
    fun `computeTuningInsight calculates weight share and k range`() {
        val insight =
            AdminAnalytics.computeTuningInsight(
                GridSearchConfigDTO(
                    kNeighbors = listOf(3, 5, 11),
                    textWeight = 1.5f,
                    metadataWeight = 0.5f,
                ),
            )

        assertThat(insight.textSharePercent).isEqualTo(75)
        assertThat(insight.metadataSharePercent).isEqualTo(25)
        assertThat(insight.minK).isEqualTo(3)
        assertThat(insight.maxK).isEqualTo(11)
        assertThat(insight.summary).contains("Semantic-first")
    }

    @Test
    fun `buildActionableInsights flags quote friction and dominant segment`() {
        val feedbackAnalytics =
            FeedbackAnalytics(
                totalCount = 4,
                acceptedCount = 1,
                bookedCount = 0,
                adjustedCount = 2,
                declinedCount = 1,
                conversionPercent = 25,
                adjustmentPercent = 50,
                averageActualRate = 2300f,
                averageRateDelta = -200f,
            )
        val insights =
            AdminAnalytics.buildActionableInsights(
                health = HealthStatusDTO("HEALTHY", "pricing", "KES/hour", true, "1.0.0"),
                artifacts = ArtifactStatusDTO(true, "v1", "ds1", "gcs", "passed"),
                drift = DriftSummaryDTO(10, mapOf("mobile" to 7, "data_ai" to 3), mapOf("KE->US" to 8, "KE->KE" to 2), 2500f),
                feedbackAnalytics = feedbackAnalytics,
                telemetry = emptyList(),
            )

        assertThat(insights.any { it.severity == InsightSeverity.WARNING && it.title.contains("friction") }).isTrue()
        assertThat(insights.any { it.title.contains("Dominant traffic segment") && it.detail.contains("mobile") }).isTrue()
    }
}
