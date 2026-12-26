"""SQLite 是记录和发布清单的权威；外部记忆服务只是可选索引。

只保证本服务及已覆盖 Hook 入口的约束，不推断自然语言授权或业务验收。
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
from .assignments import AssignmentMixin
from .host_sessions import HostSessionMixin
from .task_control import TaskControlMixin
from .execution import ExecutionMixin
from .knowledge_store import KnowledgeStoreMixin
from .knowledge_index import KnowledgeIndexMixin
from .knowledge_context import KnowledgeContextMixin
from .context_storage import ContextStorageMixin
from .case_store import CaseStoreMixin
from .history_import import HistoryImportMixin
from .admin_routing import (AdminRoutingMixin, ROUTING_DEFAULTS, install_admin_routing,
                            validate_admin_routing_config)
from .work_memory import (WorkMemoryMixin, WORK_MEMORY_DEFAULTS, install_work_memory,
                          validate_work_memory_config)
from .work_summaries import WorkSummaryMixin, install_work_summaries
from .event_capture import (HOOK_KINDS, CaseCaptureMixin, ToolCapture, prepare_event, project_event, tool_outcome,
                            operation_input_conflict, business_evidence_digest, projected_evidence, native_post_result,
                            legacy_native_post_results, visible_tool_result)
from .review_packet import ReviewPacketMixin
from .knowledge_releases import KnowledgeReleaseMixin
from .knowledge_sync import KnowledgeSyncMixin
from .publication_state import PublicationStateMixin
from .scheduler import SCHEDULER_DEFAULTS, SchedulerMixin, validate_scheduler_config
from .learning_evaluation import LearningEvaluationMixin
from .semantic_retrieval import SEMANTIC_DEFAULTS, validate_semantic_config
from .software_updates import DEFAULTS as SOFTWARE_UPDATE_DEFAULTS, validate_config as validate_update_config
from .redaction import clean_text
from .runtime_storage import STORAGE_SCHEMA
from .sqlite_policy import hook_writes, transaction_wait


INVALIDATABLE_EVENT_TYPES = frozenset({
    "PostToolUse", "UserPromptSubmit", "Stop", "PublicMessageSegment", "AssistantMessage",
    "PublicMessage", "WorkSummary", "HistoryImport", "AntigravityPublicResponse",
})

CATEGORIES = {"operation", "professional", "project", "mixed", "unknown"}
TASK_STATUSES = {"active", "delivered", "cancelled", "interrupted", "paused"}
VALIDATION_LEVELS = {"reported", "tool_success"}
KNOWLEDGE_KINDS = {"fact", "solution", "pattern"}
METADATA_KEYS = {"tool", "tool_version", "error_code", "environment", "verification"}
DEFAULTS = {
    "injection_max_chars": 2400, "event_max_chars": 6000,
    "enforce_task_policy": False, "capture_deliveries": True, "allowed_tools": [], "project_aliases": {},
    "linked_workspaces": {},
    "admin": {**ROUTING_DEFAULTS, "enabled": False, "command": ["codex"], "max_calls_per_day": 100,
              "max_input_chars": 16000, "timeout_seconds": 120, "auto_publish": False,
              "max_cases_per_batch": 40, "max_calls_per_batch": 5, "max_batch_seconds": 180,
              "max_run_seconds": 600,
              "max_concurrent_calls": 1, "max_reported_tokens_per_day": None,
              "token_reservation_per_call": 4000},
    "scheduler": SCHEDULER_DEFAULTS,
    "retrieval": {"semantic": SEMANTIC_DEFAULTS},
    "software_updates": SOFTWARE_UPDATE_DEFAULTS,
    "work_memory": WORK_MEMORY_DEFAULTS,
    "hindsight": {"enabled": False, "url": "http://127.0.0.1:8888", "bank_id": "",
                  "api_key_env": "HINDSIGHT_API_KEY", "strategy": "alp_chunks",
                  "timeout_seconds": 10},
}


class ContractError(ValueError):
    pass


def normalize_event_correction(event_id, reason, expected_capture_digest):
    from .context_handle_redaction import redact_context_handle_text

    if not isinstance(event_id, str) or not event_id or len(event_id) > 128:
        raise ContractError("an exact event id is required")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise ContractError("an invalidation reason of up to 500 characters is required")
    if expected_capture_digest is not None and (not isinstance(expected_capture_digest, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected_capture_digest)):
        raise ContractError("invalid expected capture digest")
    return redact_context_handle_text(clean_text(reason.strip()))


def assert_correctable_event(event, expected_capture_digest):
    if event is None:
        raise ContractError("event not found in the current project")
    if event["type"] not in INVALIDATABLE_EVENT_TYPES:
        raise ContractError("only eligible evidence observations can be invalidated")
    if expected_capture_digest is not None and expected_capture_digest != event["capture_digest"]:
        raise ContractError("event capture changed; refresh the event before invalidating it")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


_SENSITIVE_KEY_RE = re.compile(r"(?i)(password|secret|api.?key|authorization|token)$")


def clean(value):
    """减少常见凭证进入记录；不能代替专门的数据脱敏策略。"""
    if isinstance(value, dict):
        return {k: "[REDACTED]" if _SENSITIVE_KEY_RE.search(k)
                else clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, str):
        value = clean_text(value)
    return value


def _clip_projection(text, limit):
    """Original-text intervals and separator used by the public clip helper."""
    if len(text) <= limit:
        return [(0, len(text))], ""
    marker = "\n...[truncated]...\n"
    if limit <= len(marker):
        return [(0, max(0, limit))], ""
    head = (limit - len(marker)) // 2
    return [(0, head), (len(text) - (limit - len(marker) - head), len(text))], marker


def clip(text, limit):
    """保留首尾，错误原因常在日志末尾；字符预算不等于 token 预算。"""
    ranges, separator = _clip_projection(text, limit)
    return separator.join(text[start:end] for start, end in ranges)


def metadata(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - METADATA_KEYS or any(
            not isinstance(v, str) or len(v) > 500 for v in value.values()):
        raise ContractError("metadata must contain supported string fields")
    return {k: clean(v).strip() for k, v in value.items() if v.strip()}


def knowledge_fingerprint(body):
    # 来源不同不应制造重复知识；适用条件不同必须保留为不同条目。
    return digest({**{k: body.get(k, {}) if k == "metadata" else body[k] for k in
                    ("title", "content", "category", "applicability", "limitations", "validation_level", "metadata")},
                   "knowledge_kind": body.get("knowledge_kind", "solution")})


def knowledge_filters(value):
    """检索字段独立于工具 metadata，分类与知识用途都可精确筛选。"""
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - METADATA_KEYS - {"category", "knowledge_kind"}:
        raise ContractError("unsupported knowledge filters")
    if any(not isinstance(v, str) or not v.strip() or len(v) > 500 for v in value.values()):
        raise ContractError("knowledge filters must contain nonempty string fields")
    result = {k: clean(v).strip() for k, v in value.items()}
    if result.get("category", "unknown") not in CATEGORIES or result.get("knowledge_kind", "solution") not in KNOWLEDGE_KINDS:
        raise ContractError("invalid knowledge category or kind filter")
    return result




SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, generation INTEGER NOT NULL DEFAULT 0,
 revocation_epoch INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS project_paths(path TEXT PRIMARY KEY,project TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS session_projects(conversation TEXT PRIMARY KEY,project TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS host_state(id INTEGER PRIMARY KEY CHECK(id=1),epoch INTEGER NOT NULL);
INSERT OR IGNORE INTO host_state VALUES(1,0);
CREATE TABLE IF NOT EXISTS host_notifications(id TEXT PRIMARY KEY,epoch INTEGER NOT NULL,created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS context_access(handle TEXT PRIMARY KEY,project TEXT NOT NULL,
 conversation TEXT NOT NULL,agent TEXT NOT NULL,host_epoch INTEGER NOT NULL,created REAL NOT NULL,
 UNIQUE(project,conversation,agent,host_epoch));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, project TEXT NOT NULL, conversation TEXT NOT NULL,
 revision INTEGER NOT NULL, goal TEXT NOT NULL, scope TEXT NOT NULL, status TEXT NOT NULL,
 updated REAL NOT NULL, UNIQUE(project,conversation));
CREATE TABLE IF NOT EXISTS task_snapshots(project TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,
 conversation TEXT NOT NULL,goal TEXT NOT NULL,scope TEXT NOT NULL,status TEXT NOT NULL,updated REAL NOT NULL,
 PRIMARY KEY(project,id,revision));
CREATE TABLE IF NOT EXISTS contexts(project TEXT NOT NULL, conversation TEXT NOT NULL,
 epoch INTEGER NOT NULL DEFAULT 0, injected TEXT NOT NULL DEFAULT '[]', last_query TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(project,conversation));
CREATE TABLE IF NOT EXISTS subagent_contexts(project TEXT NOT NULL,conversation TEXT NOT NULL,agent TEXT NOT NULL,
 epoch INTEGER NOT NULL DEFAULT 0,injected TEXT NOT NULL DEFAULT '[]',last_query TEXT NOT NULL DEFAULT '',
 shown TEXT NOT NULL DEFAULT '[]',PRIMARY KEY(project,conversation,agent));
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, project TEXT NOT NULL, conversation TEXT NOT NULL,
 task_id TEXT, task_revision INTEGER, agent TEXT, operation TEXT, type TEXT NOT NULL,
 outcome TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS events_scope ON events(project,conversation,created);
CREATE TABLE IF NOT EXISTS operations(project TEXT NOT NULL, id TEXT NOT NULL, conversation TEXT NOT NULL,
 task_id TEXT, task_revision INTEGER, agent TEXT, state TEXT NOT NULL, last_event TEXT NOT NULL,
 PRIMARY KEY(project,id));
CREATE TABLE IF NOT EXISTS problems(id TEXT PRIMARY KEY, project TEXT NOT NULL, conversation TEXT NOT NULL,
 task_id TEXT, task_revision INTEGER, revision INTEGER NOT NULL, summary TEXT NOT NULL,
 category TEXT NOT NULL, status TEXT NOT NULL, knowledge_id TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS problem_events(problem TEXT NOT NULL, event TEXT NOT NULL,
 PRIMARY KEY(problem,event));
CREATE TABLE IF NOT EXISTS candidates(id TEXT PRIMARY KEY, project TEXT NOT NULL, problem TEXT NOT NULL,
 problem_revision INTEGER NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS knowledge(project TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,
 body TEXT NOT NULL,created REAL NOT NULL,PRIMARY KEY(project,id,revision));
CREATE INDEX IF NOT EXISTS knowledge_recent ON knowledge(project,created DESC,id,revision);
CREATE TABLE IF NOT EXISTS knowledge_fingerprints(project TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,
 fingerprint TEXT NOT NULL,PRIMARY KEY(project,id,revision));
CREATE INDEX IF NOT EXISTS knowledge_duplicates ON knowledge_fingerprints(project,fingerprint);
CREATE TABLE IF NOT EXISTS active(project TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,
 PRIMARY KEY(project,id));
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(project UNINDEXED,id UNINDEXED,
 revision UNINDEXED,text);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY,body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,project TEXT NOT NULL,kind TEXT NOT NULL,
 payload TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,
 next_try REAL NOT NULL DEFAULT 0,lease TEXT,lease_until REAL NOT NULL DEFAULT 0,error TEXT);
CREATE TABLE IF NOT EXISTS admin_calls(id TEXT PRIMARY KEY,project TEXT NOT NULL,problem TEXT NOT NULL,
 revision INTEGER NOT NULL,day TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS problems_pending ON problems(project,status,created);
CREATE INDEX IF NOT EXISTS operations_task ON operations(project,conversation,task_id,task_revision,state);
CREATE INDEX IF NOT EXISTS operations_inflight ON operations(project,conversation,state,agent)
 WHERE state='started' OR state='running';
CREATE INDEX IF NOT EXISTS calls_problem ON admin_calls(project,problem,revision);
CREATE TABLE IF NOT EXISTS metrics(project TEXT NOT NULL,name TEXT NOT NULL,value INTEGER NOT NULL,
 PRIMARY KEY(project,name));
CREATE TABLE IF NOT EXISTS deliveries(project TEXT NOT NULL,task_id TEXT NOT NULL,revision INTEGER NOT NULL,
 problem_id TEXT NOT NULL,PRIMARY KEY(project,task_id,revision));
CREATE TABLE IF NOT EXISTS task_states(project TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,
 write_version INTEGER NOT NULL,conversation TEXT NOT NULL,status TEXT NOT NULL,execution_epoch INTEGER NOT NULL,
 updated REAL NOT NULL,PRIMARY KEY(project,id,write_version));
CREATE TABLE IF NOT EXISTS assignments(id TEXT PRIMARY KEY,project TEXT NOT NULL,conversation TEXT NOT NULL,
 agent TEXT NOT NULL,context_handle TEXT NOT NULL UNIQUE,task_id TEXT,task_revision INTEGER,task_write_version INTEGER,
 execution_epoch INTEGER,host_epoch INTEGER NOT NULL,scope TEXT NOT NULL,created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS assignments_agent ON assignments(project,conversation,agent,host_epoch,created);
CREATE TABLE IF NOT EXISTS execution_policies(project TEXT NOT NULL,conversation TEXT NOT NULL,task_id TEXT NOT NULL,
 task_revision INTEGER NOT NULL,execution_epoch INTEGER NOT NULL,host_epoch INTEGER NOT NULL,rules TEXT NOT NULL,
 created REAL NOT NULL,PRIMARY KEY(project,conversation));
"""


class Runtime(HostSessionMixin, TaskControlMixin, ExecutionMixin, AssignmentMixin, KnowledgeContextMixin,
              ContextStorageMixin, CaseStoreMixin, CaseCaptureMixin, ReviewPacketMixin,
              KnowledgeStoreMixin, KnowledgeIndexMixin, KnowledgeReleaseMixin,
              KnowledgeSyncMixin, PublicationStateMixin, SchedulerMixin, LearningEvaluationMixin, HistoryImportMixin,
              AdminRoutingMixin, WorkMemoryMixin, WorkSummaryMixin):
    def __init__(self, home=None, config=None, *, host="codex", host_instance="default"):
        if host not in {"codex", "antigravity", "dsh"}:
            raise ContractError("unsupported host")
        if not isinstance(host_instance, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", host_instance):
            raise ContractError("invalid host instance")
        self.host, self.host_scope = host, host + ":" + host_instance
        self.host_instance = host_instance
        default_home = (Path(os.environ["LOCALAPPDATA"]) / "AgentLearning"
                        if os.environ.get("LOCALAPPDATA") else Path.home() / ".local/share/agent-learning")
        self.home = Path(home or os.environ.get("ALP_HOME") or default_home).resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        config_path = Path(os.environ.get("ALP_CONFIG", self.home / "config.json"))
        supplied = config if config is not None else (
            json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.is_file() else {})
        self.config = json.loads(encode(DEFAULTS))
        if not isinstance(supplied, dict):
            raise ContractError("configuration must be a JSON object")
        for key, value in supplied.items():
            if key == "retrieval":
                if not isinstance(value, dict) or set(value) - {"semantic"}:
                    raise ContractError("retrieval must contain supported configuration fields")
                if "semantic" in value:
                    try:
                        self.config[key]["semantic"] = validate_semantic_config(value["semantic"])
                    except ValueError as exc:
                        raise ContractError(str(exc)) from exc
            elif key == "software_updates":
                try:
                    self.config[key] = validate_update_config(value)
                except ValueError as exc:
                    raise ContractError(str(exc)) from exc
            elif key in {"admin", "hindsight", "scheduler"} and isinstance(value, dict):
                self.config[key].update(value)
            else:
                self.config[key] = value
        self.config["work_memory"] = validate_work_memory_config(self.config["work_memory"])
        self.config["admin"] = validate_admin_routing_config(self.config["admin"])
        for key in ("injection_max_chars", "event_max_chars"):
            if not isinstance(self.config[key], int) or not 128 <= self.config[key] <= 100000:
                raise ContractError(f"invalid {key}")
        for value in (self.config["enforce_task_policy"], self.config["capture_deliveries"],
                      self.config["admin"]["enabled"], self.config["admin"]["auto_publish"], self.config["hindsight"]["enabled"]):
            if not isinstance(value, bool):
                raise ContractError("enable flags must be booleans")
        validate_scheduler_config(self.config["scheduler"])
        try:
            self.config["retrieval"]["semantic"] = validate_semantic_config(self.config["retrieval"]["semantic"])
        except ValueError as exc:
            raise ContractError(str(exc)) from exc
        if not isinstance(self.config["allowed_tools"], list) or not all(isinstance(v, str) for v in self.config["allowed_tools"]):
            raise ContractError("allowed_tools must be a string array")
        if not isinstance(self.config["project_aliases"], dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                                        for k, v in self.config["project_aliases"].items()):
            raise ContractError("project_aliases must map workspace paths to project IDs")
        from .workspace_links import initialize_workspace_links
        initialize_workspace_links(self, config_path, supplied, from_disk=config is None)
        self.db = sqlite3.connect(self.home / "runtime.sqlite3", timeout=1.5, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            from .runtime_storage import storage_ready, ensure_host_scope, initialization_guard
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA foreign_keys=ON")
            if not 0 <= self.db.execute("PRAGMA user_version").fetchone()[0] <= STORAGE_SCHEMA:
                raise ContractError("unsupported runtime database version")
            if storage_ready(self) and self.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
                ensure_host_scope(self)
                return
            with initialization_guard(self):
                self.db.execute("PRAGMA journal_mode=WAL")
                # Another opener may have finished while this process waited.
                if storage_ready(self):
                    ensure_host_scope(self)
                    return
                self._initialize_storage()
        except BaseException:
            self.db.close()
            raise

    def _initialize_storage(self):
        from .runtime_storage import mark_storage_ready
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= version <= STORAGE_SCHEMA:
            raise ContractError("unsupported runtime database version")
        self.db.executescript(SCHEMA)
        if version < 2:
            self._migrate()
        if version < 3:
            with self.transaction():
                if self.db.execute("PRAGMA user_version").fetchone()[0] < 3:
                    for table in ("operations", "admin_calls"):
                        existing = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
                        if "host_epoch" not in existing:
                            self.db.execute(f"ALTER TABLE {table} ADD COLUMN host_epoch INTEGER NOT NULL DEFAULT 0")
                    self.db.execute("PRAGMA user_version=3")
        if version < 4:
            self._migrate_execution()
        if version < 5:
            self._migrate_knowledge_store()
        self._migrate_context_storage()
        self._migrate_case_store()
        self._migrate_admin_storage()
        self._migrate_publication_storage()
        self._migrate_module8_storage()
        self._migrate_audit_storage()
        with self.transaction():
            self._install_host_storage()
            from .antigravity import install_storage
            install_storage(self)
            from .dsh import install_storage as install_dsh_storage
            install_dsh_storage(self)
            from .history_import import install_storage as install_history_storage
            install_history_storage(self)
            install_admin_routing(self)
            install_work_memory(self)
            install_work_summaries(self)
            from .phase_review import install as install_phase_review
            install_phase_review(self)
            from .admin_control import install_control
            install_control(self)
            from .admin_review_flow import install_flow
            install_flow(self)
            from .candidate_references import install as install_candidate_references
            install_candidate_references(self)
            from .admin_response_store import install as install_admin_responses
            install_admin_responses(self)
            from .history_response_recovery import install as install_history_response_recovery
            install_history_response_recovery(self)
            from .knowledge_health import install as install_knowledge_health
            install_knowledge_health(self)
            from .storage_counters import install_storage_counters
            install_storage_counters(self)
            # Create the extension before signing the schema cookie. Otherwise
            # the first task update forces the next Hook through bootstrap.
            from .task_control import ensure_task_results
            ensure_task_results(self.db)
            self.db.execute("""CREATE TABLE IF NOT EXISTS event_invalidations(
                project TEXT NOT NULL,event_id TEXT NOT NULL,original_outcome TEXT NOT NULL,
                reason TEXT NOT NULL,invalidated_at REAL NOT NULL,root_event_id TEXT NOT NULL,
                PRIMARY KEY(project,event_id))""")
            if "source_event_id" not in {row[1] for row in self.db.execute("PRAGMA table_info(context_faults)")}:
                self.db.execute("ALTER TABLE context_faults ADD COLUMN source_event_id TEXT")
            if 0 < version < STORAGE_SCHEMA:
                self._fence_runtime_upgrade()
            self.db.execute(f"PRAGMA user_version={STORAGE_SCHEMA}")
            mark_storage_ready(self)

    def _fence_runtime_upgrade(self):
        """Fence old executors without interpreting a protocol upgrade as an account change."""
        if not self.db.in_transaction:
            raise ContractError("runtime upgrade requires a write transaction")
        prior_governance = self.host_epoch()
        boundary = max(prior_governance, self.db.execute(
            "SELECT COALESCE(MAX(epoch),0) FROM host_scopes").fetchone()[0]) + 1
        # Only the current account epoch of each host can be carried forward.
        # Old account bindings remain historical and must never become active.
        self.db.execute(
            "INSERT INTO admin_first_models(project,host_scope,session_epoch,conversation,model,observed,version) "
            "SELECT m.project,m.host_scope,?,m.conversation,m.model,m.observed,m.version "
            "FROM admin_first_models m JOIN host_scopes h ON h.scope=m.host_scope AND h.epoch=m.session_epoch",
            (boundary,))
        self.db.execute(
            "UPDATE admin_model_observations SET session_epoch=? WHERE EXISTS(SELECT 1 FROM host_scopes h "
            "WHERE h.scope=admin_model_observations.host_scope AND h.epoch=admin_model_observations.session_epoch)",
            (boundary,))
        # A valid uncompleted window keeps its original identity and evidence.
        # Existing failed/unknown call locks are untouched. The regular guard
        # still checks policy, task identity and source versions before review.
        self.db.execute(
            "UPDATE work_summary_links SET session_epoch=?,governance_epoch=? "
            "WHERE state IN ('pending','awaiting_evidence') AND governance_epoch=? "
            "AND EXISTS(SELECT 1 FROM host_scopes h WHERE h.scope=work_summary_links.host_scope "
            "AND h.epoch=work_summary_links.session_epoch)", (boundary, boundary, prior_governance))
        self.db.execute("UPDATE host_state SET epoch=? WHERE id=1", (boundary,))
        self.db.execute("UPDATE host_scopes SET epoch=?", (boundary,))
        self.db.execute("UPDATE history_review_requests SET state='cancelled',lease_until=NULL,updated=? "
                        "WHERE state IN ('reserved','running')", (time.time(),))
        self.db.execute(
            "UPDATE admin_calls SET state=CASE WHEN state='reserved' AND owner IS NOT NULL AND owner!='' "
            "AND launch_intent IS NULL AND started IS NULL THEN 'not_started' ELSE 'orphaned_unknown' END,"
            "finished=COALESCE(finished,?),lease_until=NULL "
            "WHERE state IN ('reserved','launch_intent','started')", (time.time(),))

    def _migrate_admin_storage(self):
        from .admin_lifecycle import install_lifecycle
        from .admin_decisions import install_decisions
        from .admin_governance import install_governance
        from .admin_queue import install_queue
        with self.transaction():
            install_lifecycle(self)
            install_decisions(self)
            install_governance(self)
            install_queue(self)
            if self.db.execute("PRAGMA user_version").fetchone()[0] < 8:
                self.db.execute("PRAGMA user_version=8")

    def _migrate_publication_storage(self):
        from .knowledge_lifecycle import install_lifecycle
        from .knowledge_releases import install_releases
        from .knowledge_sync import install_sync
        from .publication_state import install_publication_triggers
        with self.transaction():
            install_lifecycle(self)
            install_releases(self)
            install_sync(self)
            install_publication_triggers(self)
            if self.db.execute("PRAGMA user_version").fetchone()[0] < 9:
                self.db.execute("PRAGMA user_version=9")

    def _migrate_module8_storage(self):
        """调度、调用计量与采用回执共享迁移事务；重开不降低 schema。"""
        from .admin_usage import install_budget
        with self.transaction():
            install_budget(self)
            self._migrate_scheduler_storage()
            self._migrate_learning_evaluation()
            if self.db.execute("PRAGMA user_version").fetchone()[0] < 10:
                self.db.execute("PRAGMA user_version=10")

    def _migrate_audit_storage(self):
        """全量业务摘要独立保存；旧投影不补造不可恢复的内容。"""
        with self.transaction():
            if self.db.execute("PRAGMA user_version").fetchone()[0] >= 11:
                return
            existing = {row[1] for row in self.db.execute("PRAGMA table_info(events)")}
            if "business_digest" not in existing:
                self.db.execute("ALTER TABLE events ADD COLUMN business_digest TEXT")
            for row in self.db.execute("SELECT id,payload FROM events WHERE business_digest IS NULL").fetchall():
                payload = json.loads(row["payload"])
                if not projected_evidence(payload):
                    self.db.execute("UPDATE events SET business_digest=? WHERE id=?",
                                    (business_evidence_digest(payload), row["id"]))
            self.db.execute("PRAGMA user_version=11")

    def _migrate_execution(self):
        """只增加控制字段；旧来源缺少事件时点版本时保持未知。"""
        with self.transaction():
            if self.db.execute("PRAGMA user_version").fetchone()[0] >= 4:
                return
            additions = {
                "tasks": {"write_version": "INTEGER NOT NULL DEFAULT 1", "execution_epoch": "INTEGER NOT NULL DEFAULT 1"},
                "events": {"task_write_version": "INTEGER", "execution_epoch": "INTEGER", "assignment_id": "TEXT", "task_status": "TEXT", "capture_digest": "TEXT"},
                "operations": {"task_write_version": "INTEGER", "execution_epoch": "INTEGER", "assignment_id": "TEXT",
                               "decision": "TEXT NOT NULL DEFAULT 'unobserved'", "observation": "TEXT NOT NULL DEFAULT 'unknown'",
                               "conflict": "INTEGER NOT NULL DEFAULT 0", "tool_name": "TEXT"},
            }
            for table, columns in additions.items():
                existing = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
                for column, declaration in columns.items():
                    if column not in existing:
                        self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
            self.db.execute("UPDATE operations SET decision=CASE WHEN state='denied' THEN 'denied' ELSE 'unobserved' END,"
                            "observation=CASE WHEN state='denied' THEN 'unknown' ELSE state END")
            for row in self.db.execute("SELECT * FROM tasks").fetchall():
                self._write_task_state(dict(row))
            # 老句柄不能在升级后被重新归属到此刻的新任务；父身份仍可恢复。
            self.db.execute("PRAGMA user_version=4")

    def _write_task_state(self, task):
        self.db.execute("INSERT OR IGNORE INTO task_states VALUES(?,?,?,?,?,?,?,?)",
                        (task["project"], task["id"], task["revision"], task["write_version"], task["conversation"],
                         task["status"], task["execution_epoch"], task["updated"]))

    def _execution_fence(self, project, conversation, reason, pause=False):
        task = self.task(project, conversation)
        if not task:
            return None
        status = "paused" if pause and task["status"] == "active" else task["status"]
        self.db.execute("UPDATE tasks SET write_version=write_version+1,execution_epoch=execution_epoch+1,"
                        "status=?,updated=? WHERE project=? AND conversation=?", (status, time.time(), project, conversation))
        updated = self.task(project, conversation)
        self._write_task_state(updated)
        self._event(project, conversation, "ExecutionFence", {"reason": reason, "status": status,
                    "write_version": updated["write_version"], "execution_epoch": updated["execution_epoch"]},
                    task_id=updated["id"], task_revision=updated["revision"])
        return updated

    def _migrate(self):
        """原地升级并保留原记录；并发启动时在锁内重新检查列。"""
        with self.transaction():
            if self.db.execute("PRAGMA user_version").fetchone()[0] >= 2:
                return
            for table, additions in {
                    "contexts": {"shown": "TEXT NOT NULL DEFAULT '[]'"},
                    "admin_calls": {"started": "REAL", "finished": "REAL", "usage": "TEXT", "fingerprint": "TEXT"}}.items():
                existing = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
                for column, declaration in additions.items():
                    if column not in existing:
                        self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
            self.db.execute("UPDATE contexts SET shown=injected WHERE shown='[]'")
            # 旧任务当前行可能已经被替换，优先从明确 TaskUpdate 事件恢复原快照。
            for row in self.db.execute("SELECT * FROM events WHERE type='TaskUpdate' ORDER BY created").fetchall():
                body = clean(json.loads(row["payload"]))
                if row["task_id"] and isinstance(body.get("goal"), str) and isinstance(body.get("scope"), dict):
                    self.db.execute("INSERT OR REPLACE INTO task_snapshots VALUES(?,?,?,?,?,?,?,?)",
                                    (row["project"], row["task_id"], row["task_revision"], row["conversation"],
                                     body["goal"], encode(body["scope"]), body.get("status", "unknown"), row["created"]))
            for row in self.db.execute("SELECT * FROM tasks").fetchall():
                goal, scope = clean(row["goal"]), encode(clean(json.loads(row["scope"])))
                self.db.execute("UPDATE tasks SET goal=?,scope=? WHERE id=?", (goal, scope, row["id"]))
                self.db.execute("INSERT OR REPLACE INTO task_snapshots VALUES(?,?,?,?,?,?,?,?)",
                                (row["project"], row["id"], row["revision"], row["conversation"], goal, scope, row["status"], row["updated"]))
            for row in self.db.execute("SELECT id,summary FROM problems").fetchall():
                self.db.execute("UPDATE problems SET summary=? WHERE id=?", (clean(row["summary"]), row["id"]))
            for table in ("candidates", "knowledge"):
                for row in self.db.execute(f"SELECT rowid,body FROM {table}").fetchall():
                    self.db.execute(f"UPDATE {table} SET body=? WHERE rowid=?", (encode(clean(json.loads(row["body"]))), row["rowid"]))
            for row in self.db.execute("SELECT id,payload FROM outbox").fetchall():
                self.db.execute("UPDATE outbox SET payload=? WHERE id=?", (encode(clean(json.loads(row["payload"]))), row["id"]))
            for row in self.db.execute("SELECT project,id,revision,body FROM knowledge").fetchall():
                self.db.execute("INSERT OR REPLACE INTO knowledge_fingerprints VALUES(?,?,?,?)",
                                (row["project"], row["id"], row["revision"], knowledge_fingerprint(clean(json.loads(row["body"])))))
            self.db.execute("PRAGMA user_version=2")

    def close(self):
        self.db.close()

    @contextlib.contextmanager
    def transaction(self, *, event_write=False):
        with transaction_wait(self, event_write=event_write):
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def invalidate_event(self, project, event_id, reason, *, expected_capture_digest=None):
        """Audit an operator-confirmed recording error and retire its evidence atomically."""
        from .admin_handoff import review_input_lock

        reason = normalize_event_correction(event_id, reason, expected_capture_digest)
        with review_input_lock(self.home, project), self.transaction():
            event = self.db.execute("SELECT * FROM events WHERE project=? AND id=?", (project, event_id)).fetchone()
            assert_correctable_event(event, expected_capture_digest)
            previous = self.db.execute("SELECT original_outcome,reason,invalidated_at FROM event_invalidations "
                                       "WHERE project=? AND event_id=?", (project, event_id)).fetchone()
            if previous:
                if previous["reason"] != reason:
                    raise ContractError("event has already been invalidated")
                return {"status": "invalidated", "project": project, "event_id": event_id,
                        **dict(previous), "replayed": True}
            if event["outcome"] == "invalidated":
                raise ContractError("event invalidation receipt is missing")
            now = time.time()
            # Public excerpts and a Stop reconstructed from a public response
            # are projections of their exact source, not independent evidence.
            # Direct references are indexed once inside this correction. For
            # legacy case links, expand only sources reached by the correction
            # instead of pairing every observation with every old feedback.
            from .feedback_evidence import feedback_parent_queries, legacy_feedback_descendants
            exact_feedback, _ = feedback_parent_queries("scoped_feedback child", ordered=True)
            derived = self.db.execute(f"""WITH RECURSIVE scoped_feedback AS (
                SELECT rowid,* FROM events WHERE project=?1 AND conversation=?2 AND type='Feedback'
            ), relationships(id,parent_id) AS (
                SELECT child.id, CASE WHEN json_valid(child.payload) THEN CASE child.type
                    WHEN 'PublicMessageSegment' THEN json_extract(child.payload,'$.public_message_id')
                    WHEN 'Stop' THEN json_extract(child.payload,'$.proven_public_response_event') END END
                FROM events child WHERE child.project=?1 AND child.conversation=?2
                    AND child.type IN ('PublicMessageSegment','Stop')
                UNION ALL {exact_feedback}
            ), edges(id,parent_id) AS (
                SELECT id,parent_id FROM relationships WHERE parent_id IS NOT NULL GROUP BY id,parent_id
            ), affected(id) AS (
                SELECT ?3 UNION SELECT edges.id FROM affected JOIN edges ON edges.parent_id=affected.id
                UNION {legacy_feedback_descendants()}
            ) SELECT e.id,e.outcome FROM affected a CROSS JOIN events e ON e.id=a.id
                WHERE e.project=?1 AND e.outcome!='invalidated'""", (project, event["conversation"], event_id)).fetchall()
            self.db.executemany("INSERT INTO event_invalidations VALUES(?,?,?,?,?,?)",
                                ((project, row["id"], row["outcome"], reason, now, event_id) for row in derived))
            affected_ids = encode([row["id"] for row in derived])
            self.db.execute("UPDATE events SET outcome='invalidated' WHERE project=? "
                            "AND id IN (SELECT value FROM json_each(?))", (project, affected_ids))
            self.db.execute("UPDATE context_faults SET state='done',results='[]' WHERE project=? AND conversation=? "
                            "AND source_event_id IN (SELECT value FROM json_each(?)) AND state IN ('pending','ready')",
                            (project, event["conversation"], affected_ids))
            self.db.execute("UPDATE projects SET source_epoch=source_epoch+1 WHERE id=?", (project,))
            return {"status": "invalidated", "project": project, "event_id": event_id,
                    "original_outcome": event["outcome"], "reason": reason, "invalidated_at": now, "replayed": False}

    def project(self, cwd):
        binding = self._shared_worktree(cwd)
        return self._register_project_path(binding["workspace"] if binding else cwd)

    def _shared_worktree(self, cwd):
        if self.host != "codex":
            return None
        from .project_admission import codex_project_binding
        return codex_project_binding(cwd)

    def _register_project_path(self, cwd):
        resolved = Path(cwd).resolve()
        path = os.path.normcase(str(resolved))
        aliases = {}
        for key, value in self.config["project_aliases"].items():
            normalized = os.path.normcase(str(Path(key).resolve()))
            if normalized in aliases and aliases[normalized] != value:
                raise ContractError("project alias collision after normalization")
            aliases[normalized] = value
        alias = next((v for k, v in sorted(aliases.items(), key=lambda pair: len(pair[0]), reverse=True)
                      if path == k or path.startswith(k.rstrip(os.sep) + os.sep)), None)
        known = self.db.execute("SELECT path,project FROM project_paths ORDER BY length(path) DESC").fetchall()
        registered = next((r for r in known if path == r["path"] or path.startswith(r["path"] + os.sep)), None)
        git_root = None
        for p in (resolved, *resolved.parents):
            if (p / ".git").exists():
                git_root = p
                break
            if p.name.lower() == "local" and p.parent.name.lower() == "build":
                break
        root = git_root or resolved
        root_path = os.path.normcase(str(root))
        exact = next((r for r in known if r["path"] == root_path), None)
        project = alias or ((exact["project"] if exact else digest(root_path)[:24]) if git_root
                            else registered["project"] if registered else digest(root_path)[:24])
        registration_path = path if alias else root_path
        # In WAL mode a read can coexist with a writer, even though an
        # INSERT OR IGNORE that changes nothing still needs the writer lock.
        existing = self.db.execute("SELECT 1 FROM project_paths p JOIN projects q ON q.id=p.project "
                                   "WHERE p.path=? AND q.id=?", (registration_path, project)).fetchone()
        if existing is None:
            # Register a new path and its project in one admission, even if
            # the first event arrives while another host is writing.
            with contextlib.nullcontext() if self.db.in_transaction else self.transaction(event_write=True):
                self.db.execute("INSERT OR IGNORE INTO projects(id) VALUES(?)", (project,))
                self.db.execute("INSERT OR IGNORE INTO project_paths VALUES(?,?)", (registration_path, project))
        from .knowledge_health import maybe_advance
        maybe_advance(self, project)
        return project

    def _rebind_completed_worktree_session(self, project, conversation, checkout):
        """Move the live binding at a new user prompt while retaining old evidence."""
        row = self.db.execute(
            "SELECT s.project FROM session_projects s JOIN project_paths p ON p.project=s.project "
            "WHERE s.conversation=? AND p.path=? AND s.project!=?",
            (conversation, os.path.normcase(str(Path(checkout))), project)).fetchone()
        if row is None:
            return
        previous = row["project"]
        task = self.task(previous, conversation)
        if task and task["status"] not in {"delivered", "cancelled"}:
            raise ContractError("worktree_project_rebind_requires_closed_task")
        if self._has_inflight_worktree_operations(previous, conversation):
            if task:
                self._reconcile_closed_worktree_operations(previous, conversation, task)
            if not task or self._has_inflight_worktree_operations(previous, conversation):
                raise ContractError("worktree_project_rebind_requires_idle_operations")
        self.db.execute("UPDATE session_projects SET project=? WHERE conversation=? AND project=?",
                        (project, conversation, previous))
        self.db.execute("DELETE FROM context_access WHERE project=? AND conversation=?", (previous, conversation))
        self._event(project, conversation, "WorkspaceProjectRebind", {"previous_project": previous})

    def _has_inflight_worktree_operations(self, project, conversation):
        return self.db.execute(
            "SELECT 1 FROM operations WHERE project=? AND conversation=? AND (state='started' OR state='running') LIMIT 1",
            (project, conversation)).fetchone() is not None

    def _reconcile_closed_worktree_operations(self, project, conversation, task):
        # Do not guess a child result from time elapsed or a parent Stop alone.
        # Recover a missing callback only if the child progressed in the same
        # turn, its original task is fenced, and a later, distinct task stopped.
        stop = self.db.execute(
            "SELECT id,created FROM events WHERE project=? AND conversation=? AND agent IS NULL AND type='Stop' "
            "AND task_id=? AND task_revision=? AND execution_epoch=? AND task_status=? AND outcome!='invalidated' "
            "ORDER BY created DESC LIMIT 1",
            (project, conversation, task["id"], task["revision"], task["execution_epoch"], task["status"])).fetchone()
        if stop is None:
            return
        candidates = self.db.execute(
            "SELECT o.id,o.last_event,o.agent,o.task_id,o.task_revision,o.execution_epoch,o.assignment_id,"
            "o.host_epoch,e.created,json_extract(e.payload,'$.turn_id') AS turn_id "
            "FROM operations o JOIN events e ON e.id=o.last_event AND e.project=o.project AND e.operation=o.id "
            "WHERE o.project=? AND o.conversation=? AND o.agent IS NOT NULL AND o.task_id<>? "
            "AND e.conversation=o.conversation AND e.agent=o.agent AND e.assignment_id=o.assignment_id "
            "AND e.task_id=o.task_id AND e.task_revision=o.task_revision AND e.execution_epoch=o.execution_epoch "
            "AND o.execution_epoch<? AND e.type='PreToolUse' AND e.created<? "
            "AND o.state='started' AND o.observation='unknown' AND o.conflict=0 "
            "AND o.decision IN ('allowed','observed')",
            (project, conversation, task["id"], task["execution_epoch"], stop["created"])).fetchall()
        for operation in candidates:
            if not operation["turn_id"]:
                continue
            closed = self.db.execute(
                "SELECT status,execution_epoch FROM task_states WHERE project=? AND conversation=? AND id=? "
                "ORDER BY write_version DESC LIMIT 1", (project, conversation, operation["task_id"])).fetchone()
            if (closed is None or closed["status"] not in {"delivered", "cancelled"}
                    or closed["execution_epoch"] <= operation["execution_epoch"]):
                continue
            progress = self.db.execute(
                "SELECT id FROM events WHERE project=? AND conversation=? AND created>? AND created<? "
                "AND type='PostToolUse' AND agent=? AND assignment_id=? AND operation<>? "
                "AND outcome NOT IN ('conflict','denied','running','started','invalidated') "
                "AND json_extract(payload,'$.turn_id')=? AND json_extract(payload,'$.host_epoch')=? "
                "ORDER BY created,id LIMIT 1",
                (project, conversation, operation["created"], stop["created"], operation["agent"],
                 operation["assignment_id"], operation["id"], operation["turn_id"], operation["host_epoch"])).fetchone()
            if progress is None:
                continue
            self.db.execute("UPDATE operations SET state='unknown' WHERE project=? AND id=?",
                            (project, operation["id"]))
            self._event(project, conversation, "WorktreeOperationReconciled", {
                "reason": "missing_callback_under_closed_assignment", "pre_event": operation["last_event"],
                "child_progress_event": progress["id"], "root_stop_event": stop["id"],
            }, task_id=operation["task_id"], task_revision=operation["task_revision"], agent_id=operation["agent"],
                operation_id=operation["id"], execution_epoch=operation["execution_epoch"],
                assignment_id=operation["assignment_id"])

    def bind_session(self, project, conversation_id):
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ContractError("conversation_id is required")
        if not self.owns_conversation(conversation_id):
            raise ContractError("context_mismatch: conversation belongs to another host")
        lookup = "SELECT project FROM session_projects WHERE conversation=?"
        row = self.db.execute(lookup, (conversation_id,)).fetchone()
        if row is None:
            self.db.execute("INSERT OR IGNORE INTO session_projects VALUES(?,?)", (conversation_id, project))
            row = self.db.execute(lookup, (conversation_id,)).fetchone()
        if row is None or row[0] != project:
            raise ContractError("conversation is already bound to a different workspace")
        return project

    def host_epoch(self):
        return self.db.execute("SELECT epoch FROM host_state WHERE id=1").fetchone()[0]

    def assert_host_epoch(self, expected_epoch):
        epoch = self.host_epoch()
        if expected_epoch is not None and expected_epoch != epoch:
            raise ContractError("reconnect_required: account context changed")
        return epoch

    def _register_context(self, project, conversation_id, agent_id=None):
        self.bind_session(project, conversation_id)
        if agent_id is not None and (not isinstance(agent_id, str) or not agent_id.strip()):
            raise ContractError("agent_id must be a nonempty string")
        agent, epoch = agent_id or "", self.session_epoch()
        row = self.db.execute("SELECT handle FROM context_access WHERE project=? AND conversation=? "
                              "AND agent=? AND host_epoch=?", (project, conversation_id, agent, epoch)).fetchone()
        handle = row[0] if row else uuid.uuid4().hex
        if not row:
            self.db.execute("INSERT INTO context_access VALUES(?,?,?,?,?,?)",
                            (handle, project, conversation_id, agent, epoch, time.time()))
        if agent_id and not row:
            self._bind_assignment(project, conversation_id, agent_id, handle)
        return {"context_handle": handle, "project_id": project, "conversation_id": conversation_id,
                "agent_id": agent_id, "host_epoch": epoch}

    def register_context(self, project, conversation_id, agent_id=None, *, expected_epoch=None, _phase_guard=None):
        """仅 Hook/受信本地入口登记；MCP 不提供任意会话凭据查询或登记。"""
        with self.transaction():
            self.assert_session_epoch(expected_epoch)
            if _phase_guard:
                _phase_guard()
            return self._register_context(project, conversation_id, agent_id)

    def registered_context_handle(self, project, conversation_id, agent_id=None, *, expected_epoch=None):
        """Reuse an exact existing handle from a trusted, explicitly identified native session."""
        if not self.owns_conversation(conversation_id):
            raise ContractError("context_mismatch: conversation belongs to another host")
        if agent_id is not None and (not isinstance(agent_id, str) or not agent_id.strip()):
            raise ContractError("agent_id must be a nonempty string")
        epoch = self.assert_session_epoch(expected_epoch)
        row = self.db.execute("SELECT s.project,a.handle FROM session_projects s LEFT JOIN context_access a "
                              "ON a.conversation=s.conversation AND a.project=s.project AND a.agent=? "
                              "AND a.host_epoch=? WHERE s.conversation=?",
                              (agent_id or "", epoch, conversation_id)).fetchone()
        if row is None:
            return None
        if row["project"] != project:
            raise ContractError("conversation is already bound to a different workspace")
        return row["handle"]

    def access_context(self, project, context_handle, conversation_id=None, expected_epoch=None):
        epoch = self.assert_session_epoch(expected_epoch)
        if not isinstance(context_handle, str) or not context_handle:
            raise ContractError("session_context_required: use the handle supplied by the current hook")
        row = self.db.execute("SELECT * FROM context_access WHERE handle=?", (context_handle,)).fetchone()
        if not row:
            raise ContractError("context_mismatch: unknown context handle")
        if not self.owns_conversation(row["conversation"]):
            raise ContractError("context_mismatch: context belongs to another host")
        if row["host_epoch"] != epoch:
            raise ContractError("reconnect_required: context handle expired")
        if row["project"] != project or (conversation_id is not None and conversation_id != row["conversation"]):
            raise ContractError("context_mismatch: project or conversation does not match")
        return {"context_handle": context_handle, "project_id": project, "conversation_id": row["conversation"],
                "agent_id": row["agent"] or None, "host_epoch": epoch}

    def session_context(self, project, context_handle=None, expected_epoch=None):
        # 压缩恢复只读已验证的身份；不能从“最新会话”猜本次归属。
        from .admin_routing import _read_snapshot

        owns_snapshot = not self.db.in_transaction
        with _read_snapshot(self):
            epoch = self.assert_session_epoch(expected_epoch)
            if context_handle is None:
                result = {"project_id": project, "host_epoch": epoch, "context_bound": False, "rebind_required": True}
            else:
                access = self.access_context(project, context_handle, expected_epoch=epoch)
                parent = self.task(project, access["conversation_id"])
                assignment = self.assignment_context(project, access["conversation_id"], access["agent_id"], context_handle) if access["agent_id"] else None
                task = self.task_snapshot(project, assignment["task_id"], assignment["task_revision"],
                                          assignment["task_write_version"]) if assignment and assignment["task_id"] else None
                result = dict(access, context_bound=True, rebind_required=False, task=task if access["agent_id"] else parent,
                              assignment=assignment, parent_task=parent if access["agent_id"] else None,
                              execution=self.execution_status(project, access["conversation_id"]),
                              task_access="parent_read_only" if access["agent_id"] else "read_write")
        if owns_snapshot:
            # A WAL writer may change accounts while these consistent reads
            # run. Recheck outside our snapshot before returning a binding.
            # A caller-owned transaction keeps its own snapshot and lifetime.
            self.assert_session_epoch(epoch)
        return result

    def account_changed(self, notification_id=None):
        """宿主/操作者通知换号；不读取凭证，不按登录账户拆分项目知识。"""
        return self.scope_account_changed(notification_id)

    def task(self, project, conversation):
        row = self.db.execute("SELECT * FROM tasks WHERE project=? AND conversation=?",
                              (project, conversation)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["scope"] = json.loads(item["scope"])
        return item

    def _event(self, project, conversation, kind, payload, event_id=None, task_id=None,
               task_revision=None, agent_id=None, operation_id=None, outcome="unknown",
               task_write_version=None, execution_epoch=None, assignment_id=None, task_status=None, capture_digest=None,
               _capture_original=None, _public_segment_text=None, _native_replay_epoch=None, _feedback_refs=None,
               _input_source=None, _tool_capture=None):
        from .tool_event_input import SOURCE_FIELD, compact_payload, logical_payload

        if isinstance(payload, dict) and SOURCE_FIELD in payload:
            raise ContractError("reserved tool input source field")
        budget = self.config["event_max_chars"]
        if _tool_capture is not None:
            visible, business_digest = _tool_capture.finalize(payload)
            text = project_event(visible, budget, minimum_chars=_tool_capture.visible_chars)
            payload_digest = _tool_capture.identity
        elif _feedback_refs is None:
            text, payload_digest = prepare_event(payload, budget,
                _public_segment_text=_public_segment_text if kind == "PublicMessageSegment" else None)
        else:
            from .feedback_evidence import prepare_feedback
            text, payload_digest = prepare_feedback(payload, _feedback_refs, budget)
        ordinary_text = text
        if _native_replay_epoch is not None and '"truncated":true' in text:
            body = payload.get("turn_id") if kind == "Stop" else payload.get("tool_response")
            recorded = json.loads(text)
            # Leave ordinary Stop projections untouched when their exact turn
            # already fits. A clipped Post needs a proof of the whole result.
            if recorded.get("truncated") is True and (kind == "PostToolUse" or recorded.get("turn_id") != body):
                if _tool_capture is not None and kind == "PostToolUse":
                    replay_key = self._native_post_proof(_native_replay_epoch, visible.get("tool_response"))
                else:
                    replay_key = self._native_replay_fingerprint(kind, _native_replay_epoch, body)
                reserve = len(encode({"_native": replay_key})) - 1
                compact = json.loads(project_event(visible, budget - reserve, minimum_chars=_tool_capture.visible_chars)
                                     if _tool_capture is not None else prepare_event(payload, budget - reserve)[0])
                # Optional replay proof must not displace the observed result
                # or the established conflict and tool-identity diagnostics.
                protected = ("operation_conflict", "legacy_name_conflict", "observed_outcome", "tool_name")
                if (all(compact.get(key) == recorded.get(key) for key in protected)
                        and tool_outcome(compact.get("tool_response")) == tool_outcome(recorded.get("tool_response"))):
                    text = encode({**compact, "_native": replay_key})
        capture_digest = capture_digest or payload_digest
        input_digest = (_tool_capture.input_digest if _tool_capture is not None else
                        digest(clean(payload["tool_input"])) if "tool_input" in payload else None)
        ident = digest([project, event_id]) if event_id else str(uuid.uuid4())
        old = self.db.execute("SELECT * FROM events WHERE id=?", (ident,)).fetchone()
        if old:
            old_digest = old["capture_digest"]
            old_payload = logical_payload(self.db, project, ident, old["payload"], strict=True)
            equivalent = old_payload in (text, ordinary_text) and old_digest == capture_digest
            if not equivalent and (not old_digest or old_digest == capture_digest):
                # Use the prior projection for historical rows. An unsigned
                # row cannot prove replay using only newly masked text.
                equivalent = old_payload == prepare_event(
                    payload, self.config["event_max_chars"], _clean=clean)[0]
            if not equivalent and old_digest:
                from .capture_compat import legacy_clean, legacy_digest
                # Retain the original row/digest. Equality under the historical
                # policy verifies the complete supplied observation, including
                # fields hidden by today's stronger presentation masking.
                original = payload if _capture_original is None else _capture_original
                if old_digest == legacy_digest(original):
                    equivalent = old_payload == prepare_event(
                        payload, self.config["event_max_chars"], _clean=legacy_clean)[0]
            if not equivalent or old["type"] != kind or old["conversation"] != conversation:
                raise ContractError("event id reused with different content")
            return dict(old), False
        if task_id:
            current = self.task(project, conversation)
            if task_write_version is None and current and (current["id"], current["revision"]) == (task_id, task_revision):
                task_write_version, execution_epoch = current["write_version"], current["execution_epoch"]
                task_status = current["status"] if task_status is None else task_status
            if task_status is None and task_write_version is not None:
                state = self.db.execute("SELECT status FROM task_states WHERE project=? AND id=? AND write_version=?",
                                        (project, task_id, task_write_version)).fetchone()
                task_status = state[0] if state else None
        if kind == "PostToolUse" and _input_source:
            text = compact_payload(self.db, text, input_digest, _input_source,
                                   (project, conversation, operation_id, agent_id, task_id, task_revision,
                                    task_write_version, execution_epoch, assignment_id))
        if _tool_capture is None:
            business_digest = business_evidence_digest(payload)
        self.db.execute("INSERT INTO events(id,project,conversation,task_id,task_revision,agent,operation,type,outcome,payload,created,"
                        "task_write_version,execution_epoch,assignment_id,task_status,capture_digest,tool_input_digest,business_digest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (ident, project, conversation, task_id, task_revision, agent_id,
                         operation_id, kind, outcome, text, time.time(), task_write_version, execution_epoch, assignment_id,
                         task_status, capture_digest, input_digest, business_digest))
        # Provenance protects publication even when the optional work-memory
        # projection is disabled or unavailable. Only public records qualify.
        from .candidate_references import PUBLIC_EVENTS, record_possible_influence
        if kind in PUBLIC_EVENTS:
            record_possible_influence(self, project, ident)
        return dict(self.db.execute("SELECT * FROM events WHERE id=?", (ident,)).fetchone()), True

    def record_event(self, project, conversation, kind, payload, *, _phase_guard=None, **kwargs):
        with self.transaction():
            if _phase_guard:
                _phase_guard()
            return self._event(project, conversation, kind, payload, **kwargs)[0]





    def submit_candidate(self, project, expected_epoch=None, **body):
        required = {"problem_id", "problem_revision", "title", "content", "category", "applicability",
                    "limitations", "evidence_refs", "validation_level"}
        if not required <= set(body) or set(body) - required - {"metadata", "knowledge_kind"}:
            raise ContractError("candidate fields do not match schema")
        if (not isinstance(body["category"], str) or body["category"] not in CATEGORIES
                or not isinstance(body["validation_level"], str) or body["validation_level"] not in VALIDATION_LEVELS):
            raise ContractError("invalid candidate category or evidence level")
        if (not isinstance(body["problem_revision"], int) or isinstance(body["problem_revision"], bool)
                or body["problem_revision"] < 1):
            raise ContractError("problem_revision must be a positive integer")
        if any(not isinstance(body[key], str) or not body[key].strip() for key in
               ("title", "content", "applicability", "limitations")):
            raise ContractError("candidate text fields must be nonempty strings")
        if (not isinstance(body["problem_id"], str) or not body["problem_id"].strip()
                or not isinstance(body["evidence_refs"], list) or not body["evidence_refs"]
                or not all(isinstance(ref, str) and ref.strip() for ref in body["evidence_refs"])):
            raise ContractError("at least one source event is required")
        body = clean(body)
        body["metadata"] = metadata(body.get("metadata"))
        body["evidence_refs"] = sorted(set(body["evidence_refs"]))
        body["knowledge_kind"] = body.get("knowledge_kind", "solution")
        if not isinstance(body["knowledge_kind"], str) or body["knowledge_kind"] not in KNOWLEDGE_KINDS:
            raise ContractError("invalid knowledge kind")
        if len(encode(body)) > 30000:
            raise ContractError("candidate is too large")
        identity = digest([project, body])
        ident = identity[:32]
        with self._case_transaction():
            self.assert_host_epoch(expected_epoch)
            self.history_guard(project, body["problem_id"], expected_epoch=expected_epoch,
                               _local_action="submit", _local_candidate=body)
            previous = self.db.execute("SELECT c.id,c.status,c.body FROM candidate_identity i JOIN candidates c "
                                       "ON i.project=c.project AND i.candidate_id=c.id WHERE i.project=? AND i.fingerprint=?",
                                       (project, identity)).fetchone()
            if previous:
                if previous["body"] != encode(body):
                    raise ContractError("candidate identity does not match its body; inspect storage")
                # 已完成候选按原身份重放；旧来源变化不制造新候选绕过发布回执。
                if previous["status"] == "published":
                    return {"candidate_id": previous["id"], "status": previous["status"]}
            self._validate_sources(project, body)
            if previous:
                return {"candidate_id": previous["id"], "status": previous["status"]}
            self.db.execute("INSERT INTO candidates VALUES(?,?,?,?,?,?,?)",
                            (ident, project, body["problem_id"], body["problem_revision"], encode(body), "candidate", time.time()))
            self.db.execute("INSERT INTO candidate_identity VALUES(?,?,?)", (project, identity, ident))
        return {"candidate_id": ident, "status": "candidate"}

    def _validate_sources(self, project, body):
        from .review_evidence import available_event_sql

        # 证据有效性与历史任务准入分别核对；已正式知识的恢复不依赖导入任务继续活动。
        problem = self.db.execute("SELECT * FROM problems WHERE project=? AND id=?", (project, body["problem_id"])).fetchone()
        if not problem:
            raise ContractError("unknown problem")
        if body["problem_revision"] != problem["revision"]:
            raise ContractError("problem changed; review new evidence")
        if problem["task_id"] and not self.task_snapshot(project, problem["task_id"], problem["task_revision"]):
            raise ContractError("source task snapshot is missing")
        successful = False
        for ref in body["evidence_refs"]:
            event = self.db.execute(f"SELECT e.*,{available_event_sql('e')} AS source_available "
                                    "FROM events e JOIN problem_events p ON e.id=p.event "
                                    "WHERE e.id=? AND e.project=? AND p.problem=?", (ref, project, problem["id"])).fetchone()
            if not event:
                raise ContractError("source is absent or outside this problem")
            if not event["source_available"]:
                raise ContractError("source event explicitly invalidated")
            if event["task_id"] != problem["task_id"] or event["task_revision"] != problem["task_revision"]:
                raise ContractError("source belongs to another task revision")
            operation = self.db.execute("SELECT conflict,decision FROM operations WHERE project=? AND id=?",
                                        (project, event["operation"])).fetchone() if event["operation"] else None
            successful |= (event["type"] == "PostToolUse" and event["outcome"] == "succeeded"
                           and not (operation and (operation["conflict"] or operation["decision"] == "denied")))
        if body["validation_level"] == "tool_success" and not successful:
            raise ContractError("no observed completed tool success")




    def _metric(self, project, name, value=1):
        self.db.execute("INSERT INTO metrics VALUES(?,?,?) ON CONFLICT(project,name) DO UPDATE SET value=value+excluded.value",
                        (project, name, value))

    def status_light(self, project):
        """Read routine diagnostics without scanning event history or the review queue.

        Omitted queue/workload counts remain unknown. Routing and admission are
        observations only; neither means a dispatcher has started a model.
        """
        from .admin_control import admission_enabled
        from .admin_queue import dispatch_diagnostic
        from .admin_routing import _read_snapshot
        from .admin_usage import admin_admission_status
        from .work_memory import WORK_INDEX_VERSION

        with _read_snapshot(self):
            try:
                admission = admin_admission_status(self, project)
                budget, project_usage = admission["global_usage"], admission["project_usage"]
                dispatch = dispatch_diagnostic(self, project, check_queue=False)
            except ContractError:
                budget = {"admission_status": "invalid_configuration"}
                project_usage = {"admission_status": "invalid_configuration"}
                admission = {"admission_status": "invalid_configuration", "blocking_scope": None,
                             "project_usage": project_usage, "global_usage": budget}
                dispatch = {"phase": "idle", "reason": "invalid_configuration", "next_due": None}
            dispatch["queue_checked"] = False
            capture = {}
            if self.host == "antigravity":
                from .antigravity_health import capture_status
                capture["host_capture"] = capture_status(self, project)
            return {"project_id": project, "home": str(self.home), "host_epoch": self.session_epoch(),
                    **capture, "host_scope": self.host_scope, "knowledge_scope": "shared_project",
                    "storage_schema_version": self.db.execute("PRAGMA user_version").fetchone()[0],
                    "admin_enabled": self.admin_policy(project)["enabled"],
                    "admin_admission_enabled": bool(self.admin_policy(project)["enabled"] and admission_enabled(self, project)),
                    "admin_routing": self.admin_routing_status(project),
                    "admin_dispatch_diagnostic": dispatch, "work_summary_policy": self.work_summary_policy(project),
                    "project_usage": project_usage, "global_usage": budget, "admission": admission,
                    "work_memory": {"index_version": WORK_INDEX_VERSION,
                                    "settings": {key: self.config["work_memory"][key]
                                                 for key in ("enabled", "automatic_context", "summary_enabled")}},
                    "scheduler": {"enabled": self.config["scheduler"]["enabled"],
                                  "continuous_service_installed": False},
                    "hindsight_enabled": bool(self.config["hindsight"]["enabled"]), "details_omitted": True}

    def status(self, project):
        from .knowledge_health import report as knowledge_health_report
        from .antigravity_health import capture_status
        from .candidate_references import policy as reference_policy
        from .phase_review import status as phase_status
        from .admin_control import admission_enabled
        from .admin_queue import dispatch_diagnostic
        from .admin_usage import admin_admission_status
        from .software_updates import update_status
        counts = {}
        for table in ("events", "tasks", "problems", "candidates", "active", "outbox", "knowledge_sources", "publication_receipts",
                      "review_receipts", "governance_proposals", "knowledge_actions", "knowledge_releases", "knowledge_sync_dirty"):
            counts[table] = self.db.execute(f"SELECT COUNT(*) FROM {table} WHERE project=?", (project,)).fetchone()[0]
        counts["pending_problems"] = self.db.execute("SELECT COUNT(*) FROM problems WHERE project=? AND status='pending'", (project,)).fetchone()[0]
        from .admin_workload import workload_summary
        workload = workload_summary(self.db, project)
        counts.update(pending_review_cases=workload["stages"]["pending_review"],
                      awaiting_evidence_cases=workload["stages"]["awaiting_evidence"] + workload["stages"]["local_deferred"],
                      awaiting_approval_cases=workload["stages"]["awaiting_approval"],
                      historical_pending_units=workload["history_pending_units"])
        observed = {r[0]: r[1] for r in self.db.execute("SELECT type,COUNT(*) FROM events WHERE project=? GROUP BY type", (project,))}
        outbox_states = {r[0]: r[1] for r in self.db.execute("SELECT state,COUNT(*) FROM outbox WHERE project=? GROUP BY state", (project,))}
        phase = phase_status(self, project)
        try:
            admission = admin_admission_status(self, project)
            budget = admission["global_usage"]
            project_usage = admission["project_usage"]
            dispatch = dispatch_diagnostic(self, project, _phase_backlog=phase.get("protected_backlog"))
        except ContractError:
            budget = {"admission_status": "invalid_configuration"}
            project_usage = {"admission_status": "invalid_configuration"}
            admission = {"admission_status": "invalid_configuration", "blocking_scope": None,
                         "project_usage": project_usage, "global_usage": budget}
            dispatch = {"phase": "idle", "reason": "invalid_configuration", "next_due": None}
        capture = {"host_capture": capture_status(self, project)} if self.host == "antigravity" else {}
        return {"project_id": project, "home": str(self.home), "host_epoch": self.session_epoch(),
                **capture,
                "host_scope": self.host_scope, "governance_epoch": self.host_epoch(),
                "knowledge_scope": "shared_project", "account_detection": "host_notification_required", "counts": counts,
                "storage_schema_version": self.db.execute("PRAGMA user_version").fetchone()[0],
                "knowledge_health": knowledge_health_report(self.db, project, limit=0),
                "candidate_reference_policy": reference_policy(self, project),
                "index_version": self.db.execute("SELECT version FROM knowledge_index_state WHERE id=1").fetchone()[0],
                "observed_events": observed, "outbox_states": outbox_states,
                "workload": workload,
                "admin_enabled": self.admin_policy(project)["enabled"],
                "admin_admission_enabled": bool(self.admin_policy(project)["enabled"] and admission_enabled(self, project)),
                "admin_routing": self.admin_routing_status(project),
                "admin_dispatch_diagnostic": dispatch, "work_summary_policy": self.work_summary_policy(project),
                "phase_review": phase,
                "admin_budget": budget, "global_usage": budget, "project_usage": project_usage,
                "global_budget_policy": budget.get("budget_policy"),
                "project_budget_policy": project_usage.get("budget_policy"), "admission": admission,
                "scheduler": self.scheduler_status(project),
                "software_updates": update_status(self.home, self.config["software_updates"]),
                "history_import": self.history_status(project),
                "work_memory": self.work_memory_status(project),
                "learning_effects": self.learning_effects(project),
                "hindsight_enabled": bool(self.config["hindsight"]["enabled"]),
                "knowledge_release_head": self._release_head(project),
                "metrics": {r[0]: r[1] for r in self.db.execute("SELECT name,value FROM metrics WHERE project=?", (project,))},
                "admin_states": {r[0]: r[1] for r in self.db.execute("SELECT state,COUNT(*) FROM admin_calls WHERE project=? GROUP BY state", (project,))},
                "review_states": {r[0]: r[1] for r in self.db.execute("SELECT state,COUNT(*) FROM review_states WHERE project=? GROUP BY state", (project,))},
                "governance_states": {r[0]: r[1] for r in self.db.execute("SELECT state,COUNT(*) FROM governance_proposals WHERE project=? GROUP BY state", (project,))},
                "coverage": "configured local hooks only; unidentified agents remain unknown"}

    @staticmethod
    def outcome(response):
        return tool_outcome(response)

    def _operation_tool_names(self, project, operation, binding):
        """冻结首次明确名称；旧 NULL 台账只从完整历史事件恢复，不猜截短名称。"""
        name = binding["tool_name"] if binding else None
        if isinstance(name, str) and name.strip():
            return [name]
        if not binding:
            return []
        names = []
        rows = self.db.execute(
            "SELECT payload FROM events WHERE project=? AND operation=? "
            "AND type IN ('PreToolUse','PostToolUse') AND json_type(payload,'$.tool_name')='text' "
            "ORDER BY created,rowid", (project, operation))
        for row in rows:
            payload = json.loads(row["payload"])
            if projected_evidence(payload):
                continue
            name = payload.get("tool_name")
            if isinstance(name, str) and name.strip() and name not in names:
                names.append(name)
                if len(names) == 2:
                    break
        return names

    def _native_replay_fingerprint(self, kind, epoch, body):
        if kind == "Stop":
            return digest([kind, epoch, body])[:32]
        return self._native_post_proof(epoch, visible_tool_result(body))

    def _native_post_proof(self, epoch, visible_response):
        normalized = native_post_result(visible_response, self.host)
        # Retain the previous 128-bit proof size with less JSON overhead.
        compact = bytes.fromhex(digest(["post-tool-replay-v2", epoch, normalized])[:32])
        return base64.urlsafe_b64encode(compact).decode("ascii").rstrip("=")

    def _retired_native_hook(self, project, conversation, agent_id, epoch, kind, operation, turn, capture):
        if kind == "Stop":
            # Start from audited corrections so the normal Stop path never
            # scans the complete chat history looking for a retired turn.
            rows = self.db.execute("SELECT e.payload FROM event_invalidations i CROSS JOIN events e "
                                   "WHERE i.project=? AND e.id=i.event_id AND e.project=i.project "
                                   "AND e.conversation=? AND e.agent IS ? AND e.type='Stop'",
                                   (project, conversation, agent_id))
            fingerprint = self._native_replay_fingerprint(kind, epoch, turn)
            return any(payload.get("_native") == fingerprint
                       or (payload.get("host_epoch") == epoch and payload.get("turn_id") == turn)
                       for payload in (json.loads(row["payload"]) for row in rows))
        from .capture_compat import legacy_digest
        from .context_handle_redaction import redact_context_handles

        rows = self.db.execute("SELECT e.payload,e.capture_digest FROM events e INDEXED BY events_operation "
                               "JOIN event_invalidations i ON i.project=e.project AND i.event_id=e.id "
                               "WHERE e.project=? AND e.operation=? AND e.conversation=? AND e.agent IS ? "
                               "AND e.type='PostToolUse'", (project, operation, conversation, agent_id))
        response = fingerprint = legacy_proofs = capture_proofs = None
        for row in rows:
            payload = json.loads(row["payload"])
            if fingerprint is None:
                response = capture["tool_response"]
                fingerprint = self._native_replay_fingerprint(kind, epoch, response)
            proof = payload.get("_native")
            if isinstance(proof, str) and len(proof) == len(fingerprint):
                if proof == fingerprint:
                    return True
                # A complete current result proof rules out equivalence.
                continue
            if isinstance(proof, str) and len(proof) == 32:
                if legacy_proofs is None:
                    # Older clipped rows signed the raw response. Compare only
                    # reconstructable complete representations of this result.
                    legacy_proofs = {digest([kind, epoch, redact_context_handles(clean(body))])[:32]
                                     for body in legacy_native_post_results(response, self.host)}
                if proof in legacy_proofs:
                    return True
            if payload.get("host_epoch") != epoch:
                continue
            if not projected_evidence(payload) and "tool_response" in payload:
                if fingerprint == self._native_replay_fingerprint(kind, epoch, payload["tool_response"]):
                    return True
            # A clipped result may match only when the full capture digest
            # proves the original event even if a later callback adds input.
            if capture_proofs is None:
                capture_proofs = set()
                for body in legacy_native_post_results(response, self.host):
                    original = {**capture, "tool_response": body}
                    capture_proofs.update((digest(clean(original)), legacy_digest(original)))
                    if "tool_input" in original:
                        original.pop("tool_input")
                        capture_proofs.update((digest(clean(original)), legacy_digest(original)))
            if row["capture_digest"] in capture_proofs:
                return True
        return False

    def _apply_interrupt(self, project, conversation, agent_id):
        # Keep the predicate aligned with operations_inflight. A long-lived
        # conversation can have tens of thousands of already closed tools.
        self.db.execute("UPDATE operations SET state='unknown' WHERE project=? AND conversation=? "
                        "AND (? IS NULL OR agent=?) AND (state='started' OR state='running')",
                        (project, conversation, agent_id, agent_id))
        if not agent_id:
            from .phase_turns import reset
            reset(self, project, conversation)
            self._execution_fence(project, conversation, "interrupted", pause=True)

    def handle_hook(self, raw, *, context_delivery=True, expected_epoch=None, _phase_guard=None,
                    _adapter_event_key=None, _adapter_conflict=False, _context_outcome=None,
                    _project_binding=None):
        from .codex_receipts import ReceiptStaged
        try:
            with hook_writes(self, raw.get("hook_event_name")):
                return self._handle_hook(raw, context_delivery=context_delivery, expected_epoch=expected_epoch,
                                         _phase_guard=_phase_guard, _adapter_event_key=_adapter_event_key,
                                         _adapter_conflict=_adapter_conflict, _context_outcome=_context_outcome,
                                         _project_binding=_project_binding)
        except ReceiptStaged:
            if raw["hook_event_name"] == "Interrupt":
                return {"systemMessage": "Agent Learning [interrupt_staged] (Interrupt/database_busy) "
                        "数据库忙，中断已暂存，尚未确认暂停。后续同会话回调将核对原任务和回合。"}
            return {"systemMessage": f"Agent Learning [receipt_staged] ({raw['hook_event_name']}/database_busy) "
                    "数据库忙，仅暂存回执元数据。后续同一会话会核对补录，不会重跑工具。"}

    def _handle_hook(self, raw, *, context_delivery, expected_epoch, _phase_guard,
                     _adapter_event_key, _adapter_conflict, _context_outcome, _project_binding):
        def retired_replay():
            if _context_outcome is not None:
                _context_outcome["event_invalidated"] = True
            return {}

        # 原生身份摘要由适配器核对，不能从 Hook JSON 中注入冲突或更换去重身份。
        if _adapter_event_key is not None or _adapter_conflict:
            if (self.host != "antigravity" or not isinstance(_adapter_event_key, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", _adapter_event_key)
                    or not isinstance(_adapter_conflict, bool)):
                raise ContractError("invalid native adapter event identity")
        kind = raw.get("hook_event_name")
        if kind not in HOOK_KINDS:
            return {"systemMessage": "Agent Learning: 未覆盖的事件，未解释其状态。"}
        if not raw.get("session_id") or not raw.get("cwd"):
            raise ContractError("hook requires session_id and cwd")
        binding_scope = _project_binding or self._shared_worktree(raw["cwd"])
        inherited_worktree = binding_scope and binding_scope.get("checkout")
        project_workspace = binding_scope["workspace"] if inherited_worktree else raw["cwd"]
        project, conversation = self._register_project_path(project_workspace), str(raw["session_id"])
        tool_id, turn = raw.get("tool_use_id"), raw.get("turn_id")
        agent_id = raw.get("agent_id")
        if agent_id is not None and (not isinstance(agent_id, str) or not agent_id.strip()):
            raise ContractError("invalid hook agent_id")
        operation = digest([conversation, agent_id, tool_id] if agent_id else [conversation, tool_id]) if tool_id else None
        outcome = self.outcome(raw.get("tool_response")) if kind == "PostToolUse" else "unknown"
        # 没有宿主标识时不按内容哈希去重，两个真实的相同动作仍是两个事件。
        event_key = ([conversation, agent_id, kind, tool_id, digest(raw.get("tool_response"))] if tool_id else
                     [conversation, agent_id, kind, turn, digest(raw.get("last_assistant_message") if kind == "Stop" else raw.get("prompt"))]
                     if turn and kind in {"UserPromptSubmit", "Stop"} else None)
        payload = {k: raw[k] for k in ("tool_name", "tool_input", "tool_response", "prompt", "source",
                                     "last_assistant_message", "agent_type", "turn_id") if k in raw}
        # A wire-level projection (e.g. a large thread receipt) is already
        # partial even when its digest fits the local event storage budget.
        if kind == "PostToolUse" and raw.get("truncated") is True:
            payload["truncated"] = True
        if self.host == "codex" and kind == "SessionStart" and raw.get("source") == "resume":
            # A later task switch must distinguish no prompt from a partial one.
            payload.update({key: raw[key] for key in ("truncated", "prompt_truncated", "prompt_chars") if key in raw})
        if kind in {"UserPromptSubmit", "Stop"}:
            from .public_observations import observed_public
            payload.update({key: raw[key] for key in ("completion", "capture_coverage", "truncated",
                "prompt_truncated", "last_assistant_message_truncated") if key in raw})
            if observed_public(kind, payload):
                outcome = "reported"
        payload["agent_identity_known"] = bool(raw.get("agent_id"))
        tool_capture = ToolCapture(payload) if kind in {"PreToolUse", "PostToolUse"} else None
        capture_digest = tool_capture.identity if tool_capture is not None else digest(clean(payload))
        capture_original = dict(payload)
        legacy_event_key = event_key
        if kind == "PostToolUse" and tool_id:
            # 工具响应相同而输入/工具名不同仍是独立证据，由 operation 统一判冲突。
            event_key = [conversation, agent_id, kind, tool_id, capture_digest]
        if _adapter_event_key is not None:
            event_key = ["antigravity-v2", conversation, kind, _adapter_event_key]
        access = None
        root_stop = kind == "Stop" and not agent_id
        current_stop, current_prompt, stop_phase = True, True, None
        prompt_origin = None
        staged_stop = None
        staged_seal = False
        from .sqlite_policy import busy_timeout
        native_boundary = self.host == "codex" and not agent_id and kind in {"SessionStart", "UserPromptSubmit"}
        native_tool = self.host == "codex" and kind in {"PreToolUse", "PostToolUse"}
        native_start = native_boundary and kind == "SessionStart"
        if native_tool and self.owns_conversation(conversation):
            from .work_file_diagnostics import probe_tool_files
            probe_tool_files(self, project, raw["cwd"], raw, tool_capture)
        from .codex_receipts import event_transaction
        with event_transaction(self, project, raw, _project_binding, operation, tool_capture):
            epoch = self.assert_session_epoch(expected_epoch)
            startup_epoch = self.host_epoch() if native_start else None
            if _phase_guard:
                _phase_guard()
            if (inherited_worktree and not agent_id
                    and kind == "UserPromptSubmit" and self.owns_conversation(conversation)):
                self._rebind_completed_worktree_session(project, conversation, inherited_worktree)
            self.bind_session(project, conversation)
            native_replay = self.host in {"codex", "dsh"} and (
                kind == "Stop" and isinstance(turn, str) and bool(turn.strip()) and len(turn) <= 250
                or kind == "PostToolUse" and bool(operation) and "tool_response" in capture_original)
            if native_replay and self._retired_native_hook(
                    project, conversation, agent_id, epoch, kind, operation, turn, capture_original):
                return retired_replay()
            if kind == "PostToolUse" and event_key:
                identical_replay = False
                replay = self.db.execute("SELECT capture_digest,outcome FROM events WHERE id=?",
                                         (digest([project, [epoch, event_key]]),)).fetchone()
                if replay and replay[0] is not None:
                    from .capture_compat import matches_digest
                    if not matches_digest(replay[0], capture_digest, capture_original):
                        raise ContractError("event id reused with different content")
                    if replay["outcome"] == "invalidated":
                        return retired_replay()
                    identical_replay = True
                if (not identical_replay and tool_id and _adapter_event_key is None
                        and self.db.execute("SELECT 1 FROM events WHERE project=? AND operation=? "
                                            "AND type='PostToolUse' LIMIT 1", (project, operation)).fetchone()):
                    from .capture_compat import legacy_digest
                    old_capture = legacy_digest(capture_original)
                    old_key = [conversation, agent_id, kind, tool_id, old_capture]
                    old_replay = self.db.execute("SELECT capture_digest,outcome FROM events WHERE id=?",
                        (digest([project, [epoch, old_key]]),)).fetchone()
                    identical_replay = bool(old_replay and old_replay[0] == old_capture)
                    if identical_replay and old_replay["outcome"] == "invalidated":
                        return retired_replay()
                legacy_replay = (self.db.execute("SELECT capture_digest,payload,outcome FROM events WHERE id=?",
                    (digest([project, [epoch, legacy_event_key]]),)).fetchone() if _adapter_event_key is None else None)
                if legacy_replay:
                    from .capture_compat import matches_digest
                    legacy_matches = matches_digest(legacy_replay[0], capture_digest, capture_original)
                    if legacy_matches and legacy_replay["outcome"] == "invalidated":
                        return retired_replay()
                    identical_replay |= legacy_matches
                if legacy_replay and legacy_replay[0] is None:
                    legacy_payload = json.loads(legacy_replay["payload"])
                    if not projected_evidence(legacy_payload):
                        observable = {key: value for key, value in legacy_payload.items() if key in (
                            "tool_name", "tool_input", "tool_response", "prompt", "source",
                            "last_assistant_message", "agent_type", "turn_id")}
                        observable["agent_identity_known"] = legacy_payload.get("agent_identity_known", bool(agent_id))
                        from .capture_compat import legacy_digest
                        if legacy_digest(observable) == legacy_digest(capture_original):
                            if legacy_replay["outcome"] == "invalidated":
                                return retired_replay()
                            identical_replay = True
                if identical_replay:
                    previous = self.db.execute("SELECT * FROM operations WHERE project=? AND id=?",
                                               (project, operation)).fetchone()
                    if (not previous or previous["host_epoch"] != epoch or previous["conflict"]
                            or len(self._operation_tool_names(project, operation, previous)) < 2):
                        return {}
                    # 旧 NULL 台账的完整历史已确认矛盾；追加一次派生观察，不改原回调。
                    event_key = ["legacy-name-conflict", operation]
                    payload["legacy_name_conflict"] = True
            if kind in {"SessionStart", "UserPromptSubmit"} or kind == "SubagentStart" and agent_id:
                access = self._register_context(project, conversation, agent_id)
            payload["host_epoch"] = epoch
            # 状态判断与记录共享快照，避免并发晚到事件降级终止状态。
            task = self.task(project, conversation)
            if root_stop:
                from .phase_turns import stop_boundary
                current_stop, stop_phase = stop_boundary(self, project, conversation, task, turn, payload=payload)
            if not agent_id and kind == "UserPromptSubmit":
                from .phase_turns import prompt_boundary
                current_prompt, prompt_origin = prompt_boundary(self, project, conversation, turn)
            binding = self.db.execute("SELECT * FROM operations WHERE project=? AND id=?", (project, operation)).fetchone() if operation else None
            obsolete_operation = binding and binding["host_epoch"] != epoch
            tool_name = raw.get("tool_name")
            tool_name = tool_name if isinstance(tool_name, str) and tool_name.strip() else None
            known_tool_names = self._operation_tool_names(project, operation, binding) if not obsolete_operation else []
            fixed_tool_name = (known_tool_names[0] if known_tool_names else tool_name) if not obsolete_operation else binding["tool_name"]
            assignment = self.assignment_context(project, conversation, agent_id) if agent_id else None
            assigned = self.hook_binding(project, conversation, agent_id) if agent_id else None
            # 只有 Pre 能绑定父任务；缺少 Pre 的 Post 不能按“此刻任务”猜历史归属。
            source = ({"id": binding["task_id"], "revision": binding["task_revision"],
                       "write_version": binding["task_write_version"], "execution_epoch": binding["execution_epoch"],
                       "assignment_id": binding["assignment_id"]} if binding else assigned if agent_id else
                      task if kind != "PostToolUse" else None)
            if not current_stop or not current_prompt:
                source = None  # Retain the raw callback without lending it the latest task.
            task_id, task_revision = (source["id"], source["revision"]) if source else (None, None)
            task_write_version = source.get("write_version") if source else None
            execution_epoch = source.get("execution_epoch") if source else None
            assignment_id = source.get("assignment_id") if source else None
            denied, deny_reason = False, ""
            decision = binding["decision"] if binding else "unobserved"
            if kind == "PreToolUse":
                base_recovery = (
                    "knowledge_search", "knowledge_read", "work_memory_search", "work_memory_read",
                    "session_context", "task_update", "case_feedback", "knowledge_use", "learning_status",
                )
                recovery_tools = {"mcp__agent_learning__" + name for name in base_recovery}
                if self.host == "dsh":
                    dsh_recovery = (*base_recovery, "learning_history", "learning_browser")
                    recovery_tools |= set(dsh_recovery) | {"agent_learning_" + name for name in dsh_recovery}
                if self.config["enforce_task_policy"] and raw.get("tool_name") not in recovery_tools:
                    verdict = self.check_execution(project, conversation, task, raw, assignment)
                    denied, deny_reason = verdict["decision"] == "denied", verdict["reason"]
                    if agent_id and not assignment:
                        denied, deny_reason = True, "assignment_required"
                if binding and binding["decision"] == "denied":
                    denied, deny_reason = True, "operation_previously_denied"
                if obsolete_operation:
                    denied, deny_reason = True, "account_context_changed"
                if _adapter_conflict:
                    denied, deny_reason = True, "native_step_conflict"
                if binding and self.config["enforce_task_policy"] and raw.get("tool_name") not in recovery_tools:
                    from .capture_compat import matches_digest
                    prior_pre = self.db.execute("SELECT capture_digest FROM events WHERE project=? AND operation=? AND type='PreToolUse' "
                                                "ORDER BY created,id LIMIT 1", (project, operation)).fetchone()
                    same_round = task and (binding["task_id"], binding["task_revision"], binding["execution_epoch"]) == (
                        task["id"], task["revision"], task["execution_epoch"])
                    if not same_round:
                        denied, deny_reason = True, "operation_execution_epoch_stale"
                    elif binding["state"] not in {"started", "running"}:
                        denied, deny_reason = True, "operation_already_terminal_or_unknown"
                    elif not prior_pre or not matches_digest(prior_pre[0], capture_digest, capture_original):
                        denied, deny_reason = True, "operation_payload_mismatch"
                decision = "denied" if denied else "allowed" if self.config["enforce_task_policy"] else "observed"
                payload["control_decision"] = {"decision": decision, "reason": deny_reason or "observed"}
                if denied:
                    outcome = "denied"
            observed_outcome = outcome
            conflict = bool(binding and binding["conflict"]) or _adapter_conflict
            if binding and kind == "PostToolUse" and not obsolete_operation:
                terminals = {"succeeded", "failed", "call_completed"}
                conflict |= binding["decision"] == "denied" and outcome != "unknown"
                conflict |= binding["observation"] in terminals and outcome in terminals and binding["observation"] != outcome
                conflict |= len(known_tool_names) > 1 or bool(
                    tool_name is not None and known_tool_names and tool_name != known_tool_names[0])
                conflict |= operation_input_conflict(self, project, operation, raw, input_digest=tool_capture.input_digest)
                if conflict:
                    payload["observed_outcome"] = outcome
                    payload["operation_conflict"] = True
                    outcome = "conflict"
            if obsolete_operation:
                outcome = "unknown"
                payload["account_context_changed"] = True
            input_source = (binding["last_event"] if kind == "PostToolUse" and binding and not conflict
                            and not obsolete_operation and binding["decision"] in {"allowed", "observed"}
                            else None)
            identity = [epoch, event_key, decision, task["execution_epoch"] if task else None] if event_key and kind == "PreToolUse" else [epoch, event_key] if event_key else None
            if self.host == "codex" and kind == "Interrupt" and not agent_id:
                from .codex_receipts import root_interrupt_key
                interrupt_key = root_interrupt_key(self, conversation, epoch, turn)
                if interrupt_key:
                    # A recovered receipt has no native body to compare. The
                    # same root turn cannot interrupt a replacement task.
                    if self.db.execute("SELECT 1 FROM events WHERE id=?",
                                       (digest([project, interrupt_key]),)).fetchone():
                        return {}
                    identity = interrupt_key
            event, fresh = self._event(project, conversation, kind, payload, event_id=identity,
                                       task_id=task_id, task_revision=task_revision,
                                       agent_id=agent_id, operation_id=operation, outcome=outcome,
                                       task_write_version=task_write_version, execution_epoch=execution_epoch, assignment_id=assignment_id,
                                       capture_digest=capture_digest, _capture_original=capture_original,
                                       _native_replay_epoch=epoch if native_replay else None,
                                       _input_source=input_source, _tool_capture=tool_capture)
            if not fresh and event["outcome"] == "invalidated":
                return retired_replay()
            if fresh and current_prompt and not agent_id and kind == "UserPromptSubmit":
                from .phase_turns import observe_prompt
                observe_prompt(self, project, conversation, event["id"], turn)
            if (fresh and not agent_id and kind == "SessionStart"
                    and raw.get("source") in {None, "startup", "resume", "clear"}):
                from .phase_turns import reset
                reset(self, project, conversation)
            if fresh and stop_phase:
                from .phase_turns import observe_stop
                observe_stop(self, project, conversation, event["id"], turn, stop_phase)
            if fresh and current_stop and current_prompt and not agent_id and kind in {"SessionStart", "UserPromptSubmit", "Stop"}:
                try:
                    self.admin_observe_model(project, conversation, raw.get("model"), expected_epoch=epoch)
                except ContractError:
                    # 宿主诊断字段不合法不能阻断用户任务或推定另一个模型。
                    self._metric(project, "admin_model_observation_rejected")
            # 重播 Pre 的新拒绝作为独立事件保存，不改写原许可和已观察结果。
            if operation and (kind == "PostToolUse" or kind == "PreToolUse" and not binding):
                state = "denied" if denied else "started" if kind == "PreToolUse" else outcome
                old_state = binding["state"] if binding else None
                observation = binding["observation"] if binding else "unknown"
                if kind == "PostToolUse":
                    observation = "unknown" if obsolete_operation else "conflict" if conflict else observed_outcome
                    if binding and binding["observation"] in {"succeeded", "failed", "call_completed"} and observation in {"started", "running", "unknown"}:
                        observation = binding["observation"]
                if obsolete_operation:
                    state = "unknown"
                elif conflict:
                    state = "conflict"
                elif old_state in {"succeeded", "failed", "call_completed"} and state in {"started", "running", "unknown"}:
                    state = old_state
                self.db.execute("INSERT INTO operations(project,id,conversation,task_id,task_revision,agent,state,last_event,host_epoch,"
                                "task_write_version,execution_epoch,assignment_id,decision,observation,conflict,tool_name) "
                                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(project,id) "
                                "DO UPDATE SET state=excluded.state,last_event=excluded.last_event,decision=excluded.decision,"
                                "observation=excluded.observation,conflict=excluded.conflict,"
                                "tool_name=CASE WHEN operations.tool_name IS NULL OR trim(operations.tool_name)='' "
                                "THEN excluded.tool_name ELSE operations.tool_name END",
                                (project, operation, conversation, task_id, task_revision,
                                 agent_id, state, event["id"], epoch, task_write_version, execution_epoch, assignment_id,
                                 decision, observation, int(conflict), fixed_tool_name))
            if (fresh and native_tool and kind == "PreToolUse" and not agent_id and operation
                    and not binding and not denied and task and task["status"] == "active"):
                from .codex_receipts import reconcile_task_switch
                reconcile_task_switch(self.db, event, turn, epoch)
            if fresh and kind == "PostToolUse":
                self._capture_tool_case(project, conversation, agent_id, event, outcome, raw,
                                        {"id": task_id, "revision": task_revision}, source, epoch, operation, tool_capture)
                if (self.host == "dsh" and operation and not agent_id and not task and not task_id
                        and outcome == "failed" and tool_name):
                    from .dsh import queue_orphan_fault
                    queue_orphan_fault(self, project, conversation, epoch, event["id"], raw, capture=tool_capture)
            if fresh and kind == "Interrupt":
                self._apply_interrupt(project, conversation, agent_id)
            if fresh and kind == "SubagentStop" and agent_id:
                self.db.execute("UPDATE operations SET state='unknown' WHERE project=? AND conversation=? "
                                "AND agent=? AND (state='started' OR state='running')", (project, conversation, agent_id))
            if fresh and kind == "SessionStart" and not agent_id and raw.get("source") in {None, "startup", "resume", "clear"}:
                self.db.execute("UPDATE operations SET state='unknown' WHERE project=? AND conversation=? "
                                "AND agent IS NULL AND state='started'", (project, conversation))
            if fresh and root_stop and current_stop:
                # 同步工具调用若到回合结束仍停留在 started（从未收到 PostToolUse 转为后台 running 或终态），
                # 收敛本 root 的缺失回执；子 Agent 与已确认后台 running 操作保持各自生命周期。
                self.db.execute("UPDATE operations SET state='unknown' WHERE project=? AND conversation=? "
                                "AND agent IS NULL AND state='started'", (project, conversation))
            if fresh and current_prompt and not agent_id and kind in {"UserPromptSubmit", "SessionStart"}:
                from .phase_window import observe
                observe(self, project, conversation, task, event)
            if fresh and current_prompt and kind == "UserPromptSubmit" and not agent_id and str(raw.get("prompt", "")).strip().lower().strip("。.!！ ") not in {
                    "继续", "继续吧", "接着", "continue", "go on"}:
                self._execution_fence(project, conversation, "new_user_prompt")
            if kind == "SessionStart" and raw.get("source") == "clear" and not agent_id:
                self._execution_fence(project, conversation, "context_cleared", pause=True)
            if fresh and stop_phase:
                # Commit the native event and recovery request before derived evidence.
                staged_seal = self._register_stop_requests(project, event["id"], raw["cwd"], conversation, raw)
                staged_stop = self.host_epoch()
            elif fresh and root_stop and current_stop:
                self._capture_delivery(project, conversation, task, event, raw)
            if kind == "Interrupt":
                # Interrupt has no work-memory projection. Leave optional
                # repairs for a normal callback outside its three-second limit.
                return {}
            if fresh and current_stop and current_prompt and staged_stop is None:
                self._work_capture_safely(project, event["id"], raw["cwd"], raw=raw, _tool_capture=tool_capture,
                                          summarize=kind == "Stop" and not agent_id,
                                          conversation=conversation,
                                          native_context_hint=_adapter_event_key is not None
                                          or (self.host == "dsh" and kind == "PostToolUse" and not binding))
            elif not fresh and current_stop:
                self._work_repair_safely(project)
        if not current_stop or (not current_prompt and not prompt_origin):
            return {}
        from .scheduler_wakeup import pending as pending_scheduler_wake
        wake_request = None
        if not agent_id and kind in {"UserPromptSubmit", "Stop", "SessionStart"}:
            try:
                wake_request = pending_scheduler_wake(self, project)
            except (ValueError, TypeError, sqlite3.Error):
                pass  # Optional recovery cannot discard this event or context.
        schedule_warning = None
        early_wake = staged_seal and wake_request is not None and wake_request["event_id"] == event["id"]
        if early_wake:
            def stop_guard():
                self.assert_session_epoch(epoch)
                if _phase_guard:
                    _phase_guard()

            # The original Stop and both recovery requests are already visible
            # to the finite runner even if the host interrupts local capture.
            schedule_warning = self._dispatch_scheduler_wake(
                project, project_workspace, expected_epoch=staged_stop, _phase_guard=stop_guard, event_id=event["id"])
        if staged_stop is not None:
            try:
                with self.transaction():
                    self.assert_session_epoch(epoch)
                    if _phase_guard:
                        _phase_guard()
                    if self.host_epoch() == staged_stop and self.db.execute(
                            "SELECT 1 FROM events WHERE project=? AND id=? AND outcome!='invalidated'",
                            (project, event["id"])).fetchone():
                        self._capture_delivery(project, conversation, task, event, raw)
                        self._work_capture_safely(project, event["id"], raw["cwd"], raw=raw, summarize=True,
                                                  conversation=conversation, stop_requests_recorded=True)
            except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
                # The committed Stop remains recoverable by the exact phase receipt.
                pass
        update_notice_event = (fresh and current_prompt and not agent_id and self.config["software_updates"]["enabled"]
                              and (kind == "UserPromptSubmit" or kind == "SessionStart"
                                   and raw.get("source") in {None, "startup", "resume"}))
        if update_notice_event and kind == "SessionStart":
            schedule_warning = self._schedule_software_update(raw["cwd"])
        dispatch_wake = (not early_wake and (fresh and kind in {"Stop", "SessionStart"} or wake_request is not None)
                         and self.config["scheduler"]["enabled"])
        if dispatch_wake and not native_start:
            warning = self._dispatch_scheduler_wake(project, project_workspace)
            schedule_warning = "\n".join(filter(None, (schedule_warning, warning))) or None
        if fresh and kind == "SessionStart" and not agent_id and raw.get("source") in {None, "startup", "resume"} and self.admin_policy(project)["enabled"] and not self.config["scheduler"]["enabled"]:
            token = None
            try:
                from .admin import _settings
                from .admin_queue import claim_dispatch, release_dispatch, dispatch_diagnostic
                _settings(self.admin_effective_config(project))
                if dispatch_diagnostic(self, project).get("reason") == "ready":
                    token = claim_dispatch(self, project)
                    if token:
                        self._launch_admin(project_workspace, token)
            except (OSError, ValueError, TypeError, sqlite3.Error):
                if token:
                    try:
                        release_dispatch(self, project, token)
                    except sqlite3.Error:
                        pass
                try:
                    self._metric(project, "admin_schedule_failed")
                except sqlite3.Error:
                    pass
                warning = "Agent Learning: event_recorded; admin_schedule_failed，事件已保存，后台整理未确认启动。"
                schedule_warning = "\n".join(filter(None, (schedule_warning, warning)))
        if denied:
            return {"hookSpecificOutput": {"hookEventName": kind, "permissionDecision": "deny",
                    "permissionDecisionReason": "Agent Learning: 当前任务状态或执行范围不允许此调用：" + deny_reason}}
        if kind == "PreToolUse" and context_delivery:
            try:
                text = self._context(project, conversation, agent_id=agent_id, expected_epoch=epoch, tool_only=True,
                                     workspace=raw["cwd"], raw=raw)
            except sqlite3.OperationalError as exc:
                from .sqlite_policy import is_busy_error
                if not native_tool or not is_busy_error(exc):
                    raise
                # The event is durable. Do not replay it or expose a partial
                # context. Preserve dispatch's fail-closed execution guard.
                warning = ("Agent Learning [event_recorded] (PreToolUse/context/database_busy) "
                           "调用前事件已保存，数据库繁忙，本次未返回知识上下文。")
                if self.config["enforce_task_policy"]:
                    return {"hookSpecificOutput": {"hookEventName": kind, "permissionDecision": "deny",
                            "permissionDecisionReason": warning + "执行保护已阻止本次调用。"}}
                return {"systemMessage": warning}
            if text:
                return {"hookSpecificOutput": {"hookEventName": kind, "additionalContext":
                        text}}
        if kind in {"UserPromptSubmit", "SessionStart", "SubagentStart"}:
            if kind == "SubagentStart" and not agent_id:
                return {"hookSpecificOutput": {"hookEventName": kind, "additionalContext":
                        "Agent Learning: 子 Agent 身份未知，未分配写入句柄；继承当前任务边界，可按项目检索知识，不猜测会话归属。"}}
            # Recover context after an identical prompt response is lost. A
            # replay with a different projection cannot query as a new prompt.
            source_event = event["id"] if kind == "UserPromptSubmit" else None
            query = raw.get("prompt", "")
            if prompt_origin and prompt_origin != source_event:
                query, source_event = "", None
            try:
                text = self._context(project, conversation, query, compact=kind == "SessionStart" and raw.get("source") in {"compact", "clear"},
                                     agent_id=agent_id, context_handle=access["context_handle"], expected_epoch=access["host_epoch"],
                                     _outcome=_context_outcome, workspace=raw["cwd"], raw=raw,
                                     _source_event_id=source_event)
            except sqlite3.OperationalError as exc:
                from .sqlite_policy import is_busy_error
                if not native_boundary or not is_busy_error(exc):
                    raise
                # The event transaction committed above. Never replay it or
                # return an unchecked context from an incomplete assembly.
                label = "启动" if native_start else "提问"
                warning = (f"Agent Learning [event_recorded] ({kind}/context/database_busy) "
                           f"{label}事件已保存，数据库繁忙，本次未返回知识上下文。")
                return {"systemMessage": "\n".join(filter(None, (schedule_warning, warning)))}
            if dispatch_wake and native_start:
                # Finish the checked context before a finite runner can acquire
                # the writer. A busy optional wake must not lose that context.
                with busy_timeout(self.db, 100):
                    warning = self._dispatch_scheduler_wake(project, project_workspace, defer_refresh=True,
                                                            expected_epoch=startup_epoch)
                schedule_warning = "\n".join(filter(None, (schedule_warning, warning))) or None
            if text:
                result = {"hookSpecificOutput": {"hookEventName": kind, "additionalContext": text[:self.config["injection_max_chars"]]}}
                if schedule_warning:
                    result["systemMessage"] = schedule_warning
                return self._attach_software_update_notice(result, host=self.host) if update_notice_event else result
        if kind == "Stop" and fresh and self.admin_policy(project)["enabled"] and not self.config["scheduler"]["enabled"]:
            # Hook只触发独立短批次，模型分析不占用同步Hook，也不依赖Hook生命周期。
            token = None
            try:
                from .admin import _settings
                from .admin_queue import claim_dispatch, release_dispatch
                _settings(self.admin_effective_config(project))
                token = claim_dispatch(self, project)
                if token:
                    self._launch_admin(project_workspace, token)
            except (OSError, ValueError, TypeError, sqlite3.Error):
                if token:
                    try:
                        release_dispatch(self, project, token)
                    except sqlite3.Error:
                        pass
                try:
                    self._metric(project, "admin_schedule_failed")
                except sqlite3.Error:
                    pass
                return {"systemMessage": "Agent Learning: event_recorded; admin_schedule_failed，事件已保存，后台整理未确认启动。"}
        result = {"systemMessage": schedule_warning} if schedule_warning else {}
        return self._attach_software_update_notice(result, host=self.host) if update_notice_event else result

    def _launch_admin(self, workspace, dispatch_token=None):
        import subprocess
        from .admin_queue import release_dispatch, record_executor_failure, background_plan
        project = self.project(workspace)
        try:
            process = self._launch_background(workspace, "admin-drain",
                                    ["--dispatch-token", dispatch_token] if dispatch_token else [])
            # This acknowledges only Python process survival, never model work.
            # The worker must separately claim its short persistent reservation.
            try:
                code = process.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                return {"status": "dispatched", "reason": "awaiting_worker_ack"}
            if isinstance(code, int) and code != 0:
                raise ChildProcessError("administrator background worker exited before acknowledgement")
            return {"status": "dispatched", "reason": "worker_completed" if code == 0 else "awaiting_worker_ack"}
        except (OSError, ValueError) as exc:
            from .admin_providers import launch_error
            release_dispatch(self, project, dispatch_token)
            record_executor_failure(self, project, background_plan(self), "background_launch_failed", launch_error(exc))
            raise

    def _launch_scheduler(self, workspace, worker_token):
        self._launch_background(workspace, "scheduler-run", ["--all", "--worker-token", worker_token])

    def _dispatch_scheduler_wake(self, project, workspace, *, event_id=None, expected_epoch=None, _phase_guard=None,
                                 defer_refresh=False):
        token = None
        try:
            wake = self.scheduler_wake(project, expected_epoch=expected_epoch, _phase_guard=_phase_guard,
                                       event_id=event_id, _defer_refresh=defer_refresh)
            if wake == "check_wake":
                # A speculative check must not occupy the shared worker slot.
                self._launch_background(workspace, "scheduler-run", ["--all", "--check-wake", str(expected_epoch)])
            elif wake:
                token = self.claim_scheduler_worker(expected_epoch=expected_epoch, _phase_guard=_phase_guard)
                if token:
                    self._launch_scheduler(workspace, token)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            if token:
                try:
                    self.release_scheduler_worker(token)
                except sqlite3.Error:
                    pass
            try:
                self._metric(project, "scheduler_schedule_failed")
            except sqlite3.Error:
                pass
            return "Agent Learning: 事件已保存，后台调度未确认启动；待办保留。"

    def _schedule_software_update(self, workspace):
        """Hook 只读缓存及预留一次派发，网络检查在独立短进程中执行。"""
        from .software_updates import reserve_automatic_check, cancel_reserved_check
        settings = self.config["software_updates"]
        token = None
        try:
            token = reserve_automatic_check(self.home, settings)
            if token:
                self._launch_background(workspace, "update-check", ["--reservation", token])
        except (OSError, ValueError, TypeError):
            if token:
                try:
                    cancel_reserved_check(self.home, settings, token)
                except (OSError, ValueError):
                    pass
            return "Agent Learning: 后台版本检查未确认启动；当前任务继续，稍后可运行 update-check。"
        return None

    def _attach_software_update_notice(self, output, *, host="codex"):
        """Attach a complete notice outside the project knowledge character budget.

        A delivery receipt means this output was assembled, not that the user read
        or approved it. Native adapters must store their replay output beforehand.
        """
        from .software_updates import update_notice, confirm_update_notice, cancel_update_notice
        settings, notice = self.config["software_updates"], None
        try:
            notice = update_notice(self.home, settings, host=host)
            if not notice:
                return output
            result = dict(output)
            if host in {"codex", "dsh"}:
                result["systemMessage"] = "\n".join(filter(None, (result.get("systemMessage"), notice["message"])))
            else:
                result["injectSteps"] = [*result.get("injectSteps", []), {"ephemeralMessage": notice["message"]}]
            if not confirm_update_notice(self.home, settings, notice["token"]):
                cancel_update_notice(self.home, settings, notice["token"])
                return output
            return result
        except (OSError, ValueError, TypeError):
            if notice:
                try:
                    cancel_update_notice(self.home, settings, notice["token"])
                except (OSError, ValueError, TypeError):
                    pass
            return output

    def _register_stop_requests(self, project, event_id, workspace, conversation, raw):
        from .scheduler_wakeup import request as request_wake
        from .phase_seal_recovery import request as request_seal

        seal = None
        for name, callback, args in (
                ("scheduler_wake_registration", request_wake, ()),
                ("phase_seal_registration", request_seal, (raw,))):
            self.db.execute("SAVEPOINT " + name)
            try:
                result = callback(self, project, event_id, workspace, conversation, *args)
                if name == "phase_seal_registration":
                    seal = result
            except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
                self.db.execute("ROLLBACK TO " + name)
                self._metric(project, name + "_failed")
            finally:
                self.db.execute("RELEASE " + name)
        return seal is not None and seal["event_id"] == event_id

    def _work_capture_safely(self, project, event_id, workspace, *, raw=None, summarize=False, conversation=None,
                              native_context_hint=False, stop_requests_recorded=False, _tool_capture=None):
        """派生功能故障不回滚已记录的任务、事件或执行决定；可选摘要排队与普通工作记录采集彼此隔离。"""
        if not self.db.in_transaction:
            raise ContractError("work capture requires an existing event transaction")
        if summarize and conversation and not stop_requests_recorded:
            self._register_stop_requests(project, event_id, workspace, conversation, raw)
        self.db.execute("SAVEPOINT work_file_diagnostics")
        try:
            from .work_file_diagnostics import observe_event
            original = self.db.execute("SELECT * FROM events WHERE project=? AND id=?",
                                       (project, event_id)).fetchone()
            if original:
                observe_event(self, project, original, workspace, raw=raw,
                              probe=_tool_capture.file_probe if _tool_capture else None)
        except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
            self.db.execute("ROLLBACK TO work_file_diagnostics")
            self._metric(project, "work_file_diagnostics_failed")
        finally:
            self.db.execute("RELEASE work_file_diagnostics")
        # The diagnostic above observes original arguments. Downstream projections
        # only need cleaned tool fields. Preserve the legacy native toolCall alias.
        if _tool_capture is not None and "toolCall" not in raw:
            raw = _tool_capture
        self._work_repair_safely(project, exclude_event=event_id)
        from .work_recovery import register, complete, failed
        self.db.execute("SAVEPOINT work_capture_identity")
        registered = None
        try:
            registered = register(self, project, event_id, workspace, raw, pending=False)
        except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
            self.db.execute("ROLLBACK TO work_capture_identity")
            self._metric(project, "work_capture_identity_failed")
        finally:
            self.db.execute("RELEASE work_capture_identity")
        captured = False
        self.db.execute("SAVEPOINT work_capture_extension")
        try:
            if registered is None:
                # Missing original metadata must not be replaced by a later stat.
                from .work_recovery import legacy_projection
                original_event = self.db.execute("SELECT * FROM events WHERE project=? AND id=?", (project, event_id)).fetchone()
                projection = legacy_projection(self, project, dict(original_event), workspace, raw=raw) if original_event else None
            else:
                projection = registered
            self._work_capture_event(project, event_id, workspace, raw=raw,
                                     native_context_hint=native_context_hint, _file_projection=projection)
            # Cleanup is part of the optional projection: a failed DELETE must
            # roll back only this savepoint, preserving the original Hook event.
            complete(self, project, event_id)
        except (OSError, ValueError, TypeError, sqlite3.Error, ContractError) as exc:
            self.db.execute("ROLLBACK TO work_capture_extension")
            self.db.execute("RELEASE work_capture_extension")
            self._metric(project, "work_memory_capture_failed")
            if registered:
                self.db.execute("SAVEPOINT work_capture_retry_registration")
                try:
                    register(self, project, event_id, workspace, raw, projection=registered)
                    failed(self, project, event_id, exc)
                except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
                    self.db.execute("ROLLBACK TO work_capture_retry_registration")
                    self._metric(project, "work_capture_retry_registration_failed")
                finally:
                    self.db.execute("RELEASE work_capture_retry_registration")
        else:
            self.db.execute("RELEASE work_capture_extension")
            captured = True
        if captured and summarize and conversation:
            self.db.execute("SAVEPOINT work_summary_extension")
            try:
                from .phase_review import seal, scope
                if scope(self, project) is not None:
                    seal(self, project, conversation, event_id,
                         defer_prepare=self.config["scheduler"]["enabled"])
                else:
                    self._work_queue_summary(project, conversation, workspace, expected_epoch=self.host_epoch())
            except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
                self.db.execute("ROLLBACK TO work_summary_extension")
                self.db.execute("RELEASE work_summary_extension")
                self._metric(project, "work_summary_queue_failed")
            else:
                self.db.execute("RELEASE work_summary_extension")

    def _work_repair_safely(self, project, *, exclude_event=None):
        self.db.execute("SAVEPOINT work_derived_repair")
        try:
            from .work_recovery import recover
            recover(self, project, exclude_event=exclude_event)
            self._work_repair_index(project)
        except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
            self.db.execute("ROLLBACK TO work_derived_repair")
            self._metric(project, "work_derived_repair_failed")
        finally:
            self.db.execute("RELEASE work_derived_repair")

    def _launch_background(self, workspace, command, arguments):
        import subprocess
        import sys
        options = {"start_new_session": True} if os.name != "nt" else {
            "creationflags": subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS}
        env = dict(os.environ, ALP_HOME=str(self.home), ALP_DISABLED="1")
        if self.host == "codex" and command in {"admin-drain", "scheduler-run"}:
            from .host_cli import codex_background_environment
            env = codex_background_environment(env)
        root = Path(__file__).resolve().parents[1]
        env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
        entry = root / "scripts/learning.py"
        if not entry.is_file() and not (root / "release.json").exists():
            # wheel 直接运行时资源在包内；导出副本仍走同一固定脚本及内容校验。
            entry = root / "agent_learning/_plugin_resources/scripts/learning.py"
        log_path = self.home / "background.log"
        try:
            if log_path.exists() and log_path.stat().st_size > 1024 * 1024:
                log_path.replace(self.home / "background.previous.log")
        except OSError:
            # Windows 活动写句柄可能禁止重命名，轮换失败不能阻断已授权派发。
            try:
                self._metric(self.project(workspace), "background_log_rotation_deferred")
            except (OSError, sqlite3.Error):
                pass
        with log_path.open("ab") as log:
            return subprocess.Popen([sys.executable, "-B", str(entry),
                              "--host", self.host, "--host-instance", self.host_instance,
                              "--home", str(self.home), "--workspace",
                              str(workspace), command, *arguments], stdin=subprocess.DEVNULL,
                             stdout=log, stderr=log, env=env, **options)
