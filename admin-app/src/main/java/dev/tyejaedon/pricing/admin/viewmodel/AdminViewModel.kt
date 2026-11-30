package dev.tyejaedon.pricing.admin.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dev.tyejaedon.pricing.admin.data.network.dto.GridSearchConfigDTO
import dev.tyejaedon.pricing.admin.domain.AdminOutcome
import dev.tyejaedon.pricing.admin.domain.IAdminRepository
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class AdminViewModel(
    private val repository: IAdminRepository,
) : ViewModel() {
    private val _sessionState = MutableStateFlow<AdminSessionState>(AdminSessionState.Locked)
    val sessionState: StateFlow<AdminSessionState> = _sessionState.asStateFlow()

    private val _dashboardState = MutableStateFlow(AdminDashboardUiState())
    val dashboardState: StateFlow<AdminDashboardUiState> = _dashboardState.asStateFlow()

    fun unlock(token: String) {
        if (token.isBlank()) {
            _sessionState.value = AdminSessionState.Error("Enter an administrator token.")
            return
        }
        _sessionState.value = AdminSessionState.Unlocking
        repository.setAdminToken(token)
        viewModelScope.launch {
            when (val outcome = repository.fetchMetrics()) {
                is AdminOutcome.Success -> {
                    _sessionState.value = AdminSessionState.Unlocked
                    _dashboardState.update {
                        it.copy(metrics = outcome.value, tuning = outcome.value.tuning, errorMessage = null)
                    }
                    refreshAll()
                }
                is AdminOutcome.Failure -> {
                    repository.clearAdminToken()
                    _sessionState.value = AdminSessionState.Error(outcome.error.message)
                }
            }
        }
    }

    fun lock() {
        repository.clearAdminToken()
        _sessionState.value = AdminSessionState.Locked
        _dashboardState.value = AdminDashboardUiState()
    }

    fun selectTab(tab: AdminTab) {
        _dashboardState.update { it.copy(selectedTab = tab) }
    }

    fun refreshAll() {
        _dashboardState.update { it.copy(isLoading = true, errorMessage = null) }
        viewModelScope.launch {
            val healthDef = async { repository.fetchHealth() }
            val metricsDef = async { repository.fetchMetrics() }
            val artifactsDef = async { repository.fetchArtifacts() }
            val driftDef = async { repository.fetchDrift() }
            val feedbackDef = async { repository.listFeedback() }
            val profilesDef = async { repository.listProfiles() }
            val historyDef = async { repository.listHistory() }

            val healthOutcome = healthDef.await()
            val metricsOutcome = metricsDef.await()
            val artifactsOutcome = artifactsDef.await()
            val driftOutcome = driftDef.await()
            val feedbackOutcome = feedbackDef.await()
            val profilesOutcome = profilesDef.await()
            val historyOutcome = historyDef.await()

            val firstError =
                listOf(
                    metricsOutcome,
                    healthOutcome,
                    artifactsOutcome,
                    driftOutcome,
                    feedbackOutcome,
                    profilesOutcome,
                    historyOutcome,
                ).filterIsInstance<AdminOutcome.Failure>()
                    .firstOrNull()
                    ?.error
                    ?.message

            _dashboardState.update { current ->
                current.copy(
                    isLoading = false,
                    health = (healthOutcome as? AdminOutcome.Success)?.value ?: current.health,
                    metrics = (metricsOutcome as? AdminOutcome.Success)?.value ?: current.metrics,
                    tuning = (metricsOutcome as? AdminOutcome.Success)?.value?.tuning ?: current.tuning,
                    artifacts = (artifactsOutcome as? AdminOutcome.Success)?.value ?: current.artifacts,
                    drift = (driftOutcome as? AdminOutcome.Success)?.value ?: current.drift,
                    feedback = (feedbackOutcome as? AdminOutcome.Success)?.value ?: current.feedback,
                    profiles = (profilesOutcome as? AdminOutcome.Success)?.value ?: current.profiles,
                    history = (historyOutcome as? AdminOutcome.Success)?.value ?: current.history,
                    errorMessage = firstError,
                )
            }
        }
    }

    fun updateTuning(config: GridSearchConfigDTO) {
        _dashboardState.update { it.copy(isLoading = true, statusMessage = null, errorMessage = null) }
        viewModelScope.launch {
            when (val outcome = repository.updateGridSearch(config)) {
                is AdminOutcome.Success ->
                    _dashboardState.update {
                        it.copy(isLoading = false, tuning = outcome.value, statusMessage = "Grid-search config saved.")
                    }
                is AdminOutcome.Failure ->
                    _dashboardState.update { it.copy(isLoading = false, errorMessage = outcome.error.message) }
            }
        }
    }

    fun triggerRetrain() {
        _dashboardState.update { it.copy(isLoading = true, statusMessage = null, errorMessage = null) }
        viewModelScope.launch {
            when (val outcome = repository.triggerRetrain()) {
                is AdminOutcome.Success -> {
                    val result = outcome.value
                    val isErrorStatus =
                        result.error != null ||
                            result.status.equals("failed", ignoreCase = true) ||
                            result.status.equals("busy", ignoreCase = true)
                    _dashboardState.update {
                        it.copy(
                            isLoading = false,
                            retrainStatus = result,
                            statusMessage =
                                if (isErrorStatus) {
                                    null
                                } else {
                                    "Retrain job ${result.jobId}: ${result.status}"
                                },
                            errorMessage =
                                if (isErrorStatus) {
                                    result.error ?: "Retrain job ${result.status}."
                                } else {
                                    null
                                },
                        )
                    }
                    if (result.status.equals("succeeded", ignoreCase = true) ||
                        result.status.equals("completed", ignoreCase = true)
                    ) {
                        refreshAll()
                    }
                }
                is AdminOutcome.Failure ->
                    _dashboardState.update { it.copy(isLoading = false, errorMessage = outcome.error.message) }
            }
        }
    }

    fun pollRetrainStatus() {
        val jobId =
            _dashboardState.value.retrainStatus
                ?.jobId
                ?.takeIf { it.isNotBlank() } ?: return
        viewModelScope.launch {
            when (val outcome = repository.fetchRetrainStatus(jobId)) {
                is AdminOutcome.Success -> {
                    val status = outcome.value.status
                    _dashboardState.update {
                        it.copy(
                            retrainStatus = outcome.value,
                            statusMessage = "Job ${outcome.value.jobId}: $status",
                            errorMessage = outcome.value.error,
                        )
                    }
                    if (status.equals("succeeded", ignoreCase = true) ||
                        status.equals("completed", ignoreCase = true)
                    ) {
                        refreshAll()
                    }
                }
                is AdminOutcome.Failure ->
                    _dashboardState.update { it.copy(errorMessage = outcome.error.message) }
            }
        }
    }

    fun seedPlatformMentors() {
        _dashboardState.update { it.copy(isLoading = true, statusMessage = null, errorMessage = null) }
        viewModelScope.launch {
            when (val outcome = repository.seedPlatformMentors()) {
                is AdminOutcome.Success -> {
                    _dashboardState.update { it.copy(isLoading = false, statusMessage = "Platform mentors seeded.") }
                    refreshAll()
                }
                is AdminOutcome.Failure ->
                    _dashboardState.update { it.copy(isLoading = false, errorMessage = outcome.error.message) }
            }
        }
    }

    fun deleteProfile(profileId: String) {
        _dashboardState.update { it.copy(isLoading = true, statusMessage = null, errorMessage = null) }
        viewModelScope.launch {
            when (val outcome = repository.deleteProfile(profileId)) {
                is AdminOutcome.Success -> {
                    _dashboardState.update {
                        it.copy(
                            isLoading = false,
                            statusMessage =
                                if (outcome.value) {
                                    "Deleted profile $profileId."
                                } else {
                                    "Profile $profileId was not found."
                                },
                        )
                    }
                    refreshAll()
                }
                is AdminOutcome.Failure ->
                    _dashboardState.update { it.copy(isLoading = false, errorMessage = outcome.error.message) }
            }
        }
    }
}
