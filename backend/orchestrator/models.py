"""Configuration loader and Pydantic API models for Agent Tide."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, Field

from backend.paths import get_providers_config_path, get_providers_local_override_path


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = deepcopy(v)
    return merged


def load_providers_config(
    config_path: Path | None = None,
    local_override_path: Path | None = None,
) -> dict[str, Any]:
    base_path = config_path or get_providers_config_path()
    override_path = local_override_path or get_providers_local_override_path()
    data = yaml.safe_load(base_path.read_text(encoding="utf-8")) or {}
    if override_path.exists():
        override = yaml.safe_load(override_path.read_text(encoding="utf-8")) or {}
        if isinstance(override, dict):
            data = _deep_merge(data, override)
    return data


class CreateRunRequest(BaseModel):
    goal: str = Field(..., min_length=3)
    project_dir: str = Field(..., min_length=1)
    title: str | None = None
    mode: str = Field(default="power", pattern="^(eco|standard|power)$")
    cross_review: bool = True
    dry_run: bool = False
    provider_order: list[str] | None = None


class ApproveRunRequest(BaseModel):
    adjustment_note: str = ""


class ResumeRunRequest(BaseModel):
    user_note: str = ""


class AdjustPlanRequest(BaseModel):
    feedback: str = Field(..., min_length=2)


class ResumeFlawRequest(BaseModel):
    resolution_note: str = Field(..., min_length=2)
    critique_id: str | None = None
    action: str = Field(default="continue", pattern="^(continue|replan)$")


class ProviderOrderRequest(BaseModel):
    order: list[str] = Field(..., min_length=1)


class RevalidateRequest(BaseModel):
    provider: str | None = None
    workspace_dir: str | None = None
    fix_gemini_oauth: bool = False
    install_missing: bool = False


# ---- Direct Chats & Project-by-Branch Models ----
class CreateChatRequest(BaseModel):
    title: str | None = None
    kind: str = Field(default="normal", pattern="^(normal|project_branch)$")
    project_dir: str = ""
    branch_name: str = ""
    worktree_path: str = ""
    provider: str = "gemini"
    model: str = ""
    effort: str = ""
    dry_run: bool = True
    plan_mode: bool = False
    orchestrator_enabled: bool = False
    permission_mode: str = Field(default="turbo", pattern="^(review|default|auto|turbo)$")
    web_search_enabled: bool = True
    browser_enabled: bool = True


class UpdateChatRequest(BaseModel):
    title: str | None = None
    kind: str | None = Field(default=None, pattern="^(normal|project_branch)$")
    project_dir: str | None = None
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    service_tier: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]*$")
    branch_name: str | None = None
    worktree_path: str | None = None
    dry_run: bool | None = None
    plan_mode: bool | None = None
    orchestrator_enabled: bool | None = None
    orchestrator_mode: Literal["", "eco", "standard", "power"] | None = None
    permission_mode: str | None = Field(default=None, pattern="^(review|default|auto|turbo)$")
    web_search_enabled: bool | None = None
    browser_enabled: bool | None = None
    pinned: bool | None = None
    color: str | None = None
    sort_order: int | None = None


class ReorderChatsRequest(BaseModel):
    thread_ids: list[str] = Field(..., min_length=1)


class EditChatMessageRequest(BaseModel):
    content: str


class ReviewPlanRequest(BaseModel):
    action: Literal["save", "approve", "reject"]
    content: str = ""


class SendChatMessageRequest(BaseModel):
    content: str = Field(default="")
    attachment_ids: list[str] = Field(default_factory=list)
    preparation_ms: int = Field(default=0, ge=0, le=2**53 - 1)
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    dry_run: bool | None = None
    plan_mode: bool | None = None
    orchestrator_enabled: bool | None = None
    permission_mode: str | None = Field(default=None, pattern="^(review|default|auto|turbo)$")
    web_search_enabled: bool | None = None
    browser_enabled: bool | None = None


class AddProjectRequest(BaseModel):
    path: str = Field(..., min_length=1)
    name: str | None = None


class CreateWorktreeRequest(BaseModel):
    project_dir: str = Field(..., min_length=1)
    branch_name: str = Field(..., min_length=1)


class VoiceTTSRequest(BaseModel):
    text: str = Field(..., min_length=1)
    preset_id: str = Field(default="jarvis_pt")
    pronunciation: str | None = None


class VoiceCallTurnRequest(BaseModel):
    thread_id: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)


class VoiceWarmupRequest(BaseModel):
    compute_mode: str = Field(default="auto", pattern="^(auto|browser|cpu|gpu)$")
    preset_id: str = Field(default="jarvis_pt")
    project_name: str = Field(default="")


ProviderId = Literal["gemini", "claude", "codex"]
ModelId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/@+\-\[\]]*$")]


class AppSettingsUpdateRequest(BaseModel):
    user_name: str | None = None
    user_role: str | None = None
    user_context: str | None = None
    voice_engine_mode: str | None = Field(default=None, pattern="^(browser|cpu|gpu)$")
    voice_preset_id: str | None = None
    voice_pronunciation: str | None = None
    voice_custom_greeting: str | None = None
    voice_cinematic_dsp: bool | None = None
    chat_width: str | None = Field(default=None, pattern="^(comfortable|wide|full)$")
    composer_height: int | None = Field(default=None, ge=84, le=600)
    default_dry_run: bool | None = None
    chat_default_models: dict[ProviderId, ModelId] | None = None


class ModelProfileChoice(BaseModel):
    model: ModelId
    effort: str = Field(default="", pattern=r"^[a-zA-Z0-9_-]*$")


class OrchestratorSettingsRequest(BaseModel):
    mode: str | None = Field(default=None, pattern="^(eco|standard|power)$")
    cross_review: bool | None = None
    dry_run: bool | None = None
    default_project_dir: str | None = None
    model_profiles: dict[
        ProviderId,
        dict[Literal["eco", "standard", "power"], dict[Literal["planner", "executor", "escalation"], ModelProfileChoice]],
    ] | None = None


class PromoteChatRequest(BaseModel):
    mode: Literal["eco", "standard", "power"] | None = None
    cross_review: bool = True
    dry_run: bool = True


class SwitchBranchRequest(BaseModel):
    project_dir: str = Field(..., min_length=1)
    branch_name: str = Field(..., min_length=1)
    create_new: bool = False
