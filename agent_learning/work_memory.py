"""可检索的工作观察与文件索引；权威证据仍为已有 events/operations。"""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import sqlite3
import time
from typing import NamedTuple

from .automatic_relevance import BACKGROUND_SUMMARY_AGE, data_preservation_order, has_constraint
from .context_handle_redaction import context_handle_value_spans
from .review_evidence import available_event_sql
from .work_files import checkout_key, checkout_root, file_links_from_payload, normalize_file_target, current_file_version
from .workspace_links import file_workspace_roots


WORK_MEMORY_DEFAULTS = {"enabled": True, "automatic_context": True, "max_context_chars": 600,
                        "max_items": 3, "summary_enabled": False, "summary_strategy": "balanced", "summary_min_events": 2,
                        "summary_max_events": 12}
WORK_INDEX_VERSION = 3
WORK_READ_FILE_CHECK_LIMIT = 64
WORK_EXPOSURE_FILE_CHECK_LIMIT = 32
WORK_EXPOSURE_OWNER_LIMIT = 100
WORK_EXPOSURE_CALLBACK_FILE_LIMIT = 256


def _file_focus_key(item):
    return item["checkout_key"] + ":" + item["relative_path"]


def _body_projection(row):
    """Reapply current masking to legacy text without changing source evidence."""
    from .runtime import clean
    return clean(json.loads(row["body"]))


def _available_memory_sql(memory):
    source = available_event_sql("source")
    classified = (f"json_extract(CASE WHEN json_valid({memory}.body) THEN {memory}.body END,"
                  "'$.classification_source_event')")
    return ("NOT EXISTS(SELECT 1 FROM work_memory_sources s JOIN events source "
            "ON source.project=s.project AND source.id=s.event_id "
            f"WHERE s.project={memory}.project AND s.memory_id={memory}.id AND NOT {source}) "
            f"AND NOT EXISTS(SELECT 1 FROM events source WHERE source.project={memory}.project "
            f"AND source.id IN ({memory}.event_id,{classified}) AND NOT {source})")


_THREAD_HEADERS = ("## Referenced chats with Codex:", "## Referenced ChatGPT conversation:")
_REQUEST_MARKER = re.compile(r"^## (?:My request|我的请求):?[ \t]*\r?$", re.M)
_FORM_START = "<send_user_message_question_reply>"
_FORM_END = "</send_user_message_question_reply>"
_FORM_SELECTION = re.compile(
    r"^(?:是(?:的)?(?:\W|$)|我?已?(?:同意|确认|授权|允许|批准)|"
    r"(?:yes|ok(?:ay)?|approve|authorize|allow|confirm)\b)|[（(](?:推荐|recommended)[）)]$", re.I)


def _is_thread_wrapper(text):
    return text.lstrip().split("\n", 1)[0].rstrip() in _THREAD_HEADERS


def _is_form_wrapper(text):
    text = text.lstrip()
    if not text.startswith(_FORM_START):
        return False
    # A request about the tag itself can begin with its literal spelling.
    tail = text[len(_FORM_START):].lstrip(" \t")
    return not tail or tail.startswith(("\r", "\n", "[", "{"))


def _form_prompt(text):
    """Project only independent user text. Opaque selections remain searchable by ID."""
    from .context_handle_redaction import redact_context_handle_text
    from .runtime import clean
    if len(text) > 65536:
        return text
    payload = text.lstrip()[len(_FORM_START):].lstrip()
    try:
        # Locate the closing tag outside JSON strings, including quoted questions.
        replies, end = json.JSONDecoder().raw_decode(payload)
    except (ValueError, RecursionError):
        return text
    tail = payload[end:].lstrip()
    if not isinstance(replies, list) or not tail.startswith(_FORM_END):
        return text
    request = tail[len(_FORM_END):].strip()
    if request:
        return request
    answers = []
    for reply in replies:
        if not isinstance(reply, dict) or not isinstance(reply.get("answer"), str):
            return text
        answer = redact_context_handle_text(clean(reply["answer"].strip()))
        if re.search(r"[\ud800-\udfff]", answer):
            return text
        if _correction(answer) or (not _FORM_SELECTION.search(answer) and _request_has_context(answer)):
            answers.append(answer)
    return "\n".join(answers) or text


def _prompt_text(text, *, for_recall=False):
    """Keep opaque forms in history, but never query with the host's question."""
    if _is_thread_wrapper(text):
        match = _REQUEST_MARKER.search(text)
        text = text[match.end():].lstrip() if match else ""
    if not _is_form_wrapper(text):
        return text
    prompt = _form_prompt(text)
    return "" if for_recall and _is_form_wrapper(prompt) else prompt


def _work_file_risk(item):
    files = item.get("files", ())
    return bool(item.get("source_files_unverified")
                or item.get("files_count", len(files)) > len(files)
                or any(file.get("version_changed") is True or file.get("version_unverified") is True
                       for file in files))


def _work_source_recheck(item):
    """Keep disputed history auditable without repeating it as a suggestion."""
    return bool(item.get("state") in {"missing", "conflicted", "denied", "source_changed", "invalidated"}
                or item.get("candidate_reference_risk") or item.get("published_knowledge_risk"))


def _work_prompt_metadata(item):
    if item.get("type") not in {"user_request", "user_correction"}:
        return False
    summary = item.get("summary", "")
    # Later segments retain the generated title, even when the opening tag
    # has fallen outside the stored summary or its short preview.
    title = item.get("title", "").partition("：")[2]
    return (_is_thread_wrapper(summary) or title.startswith(_THREAD_HEADERS)
            or _is_form_wrapper(summary) or _is_form_wrapper(title))


def _read_file_version(relative_path, workspace, *, file_checkout=None, roots=None):
    """Bounded metadata observation; known absence differs from unreadable state."""
    try:
        if roots is None:
            root = checkout_root(workspace)
            roots = [{"path": str(root), "checkout_key": checkout_key(root), "primary": True}]
        record = next((record for record in roots if record["checkout_key"] == (file_checkout or checkout_key(workspace))), None)
        if record is None:
            return {"status": "unavailable"}
        root = Path(record["path"])
        target = normalize_file_target(str(root / relative_path), root, observe_version=False, roots=[record])
        if target is None:
            return {"status": "unavailable"}
        stat = (root / target["relative_path"]).stat()
        return {"status": "stat_observed", "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    except FileNotFoundError:
        return {"status": "missing"}
    except (OSError, ValueError, RuntimeError):
        return {"status": "unavailable"}


def _read_file_check(runtime, project, memory_id, workspace):
    """A receipt checks all recorded associations, independently of three-file UI."""
    from .runtime import digest
    rows = runtime.db.execute(
        "SELECT f.event_id,f.checkout_key,f.path_key,f.relative_path,f.relation,f.version "
        "FROM work_memory_sources s JOIN work_file_links f "
        "ON f.project=s.project AND f.event_id=s.event_id "
        "WHERE s.project=? AND s.memory_id=? "
        "ORDER BY f.event_id,f.checkout_key,f.path_key,f.relation LIMIT ?",
        (project, memory_id, WORK_READ_FILE_CHECK_LIMIT + 1)).fetchall()
    if len(rows) > WORK_READ_FILE_CHECK_LIMIT:
        return {"complete": False, "reason": "file_check_limit"}
    if not rows:
        return {"complete": True, "version": digest([])}
    if workspace is None:
        return {"complete": False, "reason": "workspace_unavailable"}
    try:
        roots = file_workspace_roots(runtime, project, workspace)
        allowed_keys = {root["checkout_key"] for root in roots}
    except (OSError, ValueError, RuntimeError):
        return {"complete": False, "reason": "workspace_unavailable"}
    versions, observations = {}, []
    for row in rows:
        if row["checkout_key"] not in allowed_keys:
            return {"complete": False, "reason": "checkout_unavailable"}
        path = row["relative_path"]
        identity = (row["checkout_key"], path)
        if identity not in versions:
            versions[identity] = _read_file_version(path, workspace, file_checkout=row["checkout_key"], roots=roots)
        current = versions[identity]
        if current.get("status") not in {"stat_observed", "missing"}:
            return {"complete": False, "reason": "file_state_unavailable"}
        observations.append([*tuple(row), current])
    return {"complete": True, "version": digest(observations)}


def _read_metadata_preview(result, max_chars, *, paginated=False):
    """Reserve page space by shortening previews, never identity or live checks."""
    from .work_read_delivery import coverage_limits
    original_limits = coverage_limits(result.get("coverage"))
    # A fixed 128-character reserve left small pages almost entirely metadata.
    # Repeated pages need only the live identity/checks, not another index card.
    target = max_chars - 128
    if paginated:
        target = 512 if result.get("offset") else max(512, max_chars // 4)
    while len(_json(result)) > target and result["files"]:
        result["files"].pop()
        result["files_omitted"] = result["files_count"] - len(result["files"])
    if len(_json(result)) > target and len(result["source_event_refs"]) > 1:
        preview = dict(result, source_refs_omitted=len(result["source_event_refs"]) - 1,
                       source_event_refs=result["source_event_refs"][:1], source_refs_truncated=True)
        if len(_json(preview)) < len(_json(result)):
            result.update(preview)
    if len(_json(result)) > target and result.get("file_state"):
        result["file_state_omitted"] = len(result["file_state"])
        result["file_state"] = None
    if len(_json(result)) > target and result.get("coverage"):
        result["coverage"] = original_limits
        result["coverage_omitted"] = True
    if len(_json(result)) > target and result.get("candidate_reference_risk"):
        result["candidate_reference_risk"] = [{"blocked": True, "details_omitted": True}]
    if len(_json(result)) > target and result.get("published_knowledge_risk"):
        result["published_knowledge_risk"] = [{"blocked": True, "details_omitted": True}]
    # Index-only hints and presentation fields do not establish source validity.
    # The immutable source_version includes the full source/risk snapshots.
    for key in ("file_focus", "summary_only", "read_required", "permission_restored",
                "created", "task_binding_known", "type", "coverage"):
        if len(_json(result)) <= target:
            break
        if key == "coverage" and original_limits:
            continue
        if key in result:
            result.pop(key)
            result["metadata_omitted"] = True
    if len(_json(result)) > target and len(result.get("title", "")) > 80:
        result["title"] = result["title"][:80]
        result["title_truncated"] = True
    if len(_json(result)) > target and result["source_event_refs"]:
        preview = dict(result, source_refs_omitted=result.get("source_refs_omitted", 0) + len(result["source_event_refs"]),
                       source_event_refs=[], source_refs_truncated=True)
        if len(_json(preview)) < len(_json(result)):
            result.update(preview)
    if paginated and len(_json(result)) > target and "title" in result:
        result.pop("title")
        result.pop("title_truncated", None)
        result["metadata_omitted"] = True


def validate_work_memory_config(value):
    from .runtime import ContractError
    if not isinstance(value, dict) or set(value) - set(WORK_MEMORY_DEFAULTS):
        raise ContractError("unsupported work_memory settings")
    result = dict(WORK_MEMORY_DEFAULTS, **value)
    for key in ("enabled", "automatic_context", "summary_enabled"):
        if not isinstance(result[key], bool):
            raise ContractError(f"work_memory.{key} must be boolean")
    if not isinstance(result["summary_strategy"], str) or result["summary_strategy"] not in {"balanced", "all_windows"}:
        raise ContractError("work_memory.summary_strategy must be balanced or all_windows")
    for key, minimum, maximum in (("max_context_chars", 128, 4000), ("max_items", 1, 10),
                                  ("summary_min_events", 1, 40), ("summary_max_events", 1, 40)):
        if isinstance(result[key], bool) or not isinstance(result[key], int) or not minimum <= result[key] <= maximum:
            raise ContractError(f"work_memory.{key} must be {minimum}..{maximum}")
    if result["summary_min_events"] > result["summary_max_events"]:
        raise ContractError("work_memory summary minimum exceeds maximum")
    return result


def install_work_memory(runtime):
    from .runtime import ContractError
    if not runtime.db.in_transaction:
        raise ContractError("work memory migration requires an existing write transaction")
    for sql in (
        "CREATE TABLE IF NOT EXISTS work_memories(project TEXT NOT NULL,id TEXT NOT NULL,event_id TEXT,revision INTEGER NOT NULL,body TEXT NOT NULL,source_hash TEXT NOT NULL,workspace_key TEXT NOT NULL,conversation TEXT NOT NULL,task_id TEXT,task_revision INTEGER,agent TEXT,created REAL NOT NULL,PRIMARY KEY(project,id),UNIQUE(project,event_id))",
        "CREATE INDEX IF NOT EXISTS work_memories_scope ON work_memories(project,conversation,created)",
        "CREATE INDEX IF NOT EXISTS work_public_message ON work_memories(project,conversation,json_extract(body,'$.public_message_id')) WHERE json_valid(body)",
        "CREATE TABLE IF NOT EXISTS work_event_checkouts(project TEXT NOT NULL,event_id TEXT NOT NULL,checkout_key TEXT NOT NULL,PRIMARY KEY(project,event_id))",
        "CREATE TABLE IF NOT EXISTS work_memory_sources(project TEXT NOT NULL,memory_id TEXT NOT NULL,event_id TEXT NOT NULL,source_hash TEXT NOT NULL,source_version TEXT NOT NULL,PRIMARY KEY(project,memory_id,event_id))",
        "CREATE VIRTUAL TABLE IF NOT EXISTS work_memory_fts USING fts5(project UNINDEXED,id UNINDEXED,text)",
        "CREATE TABLE IF NOT EXISTS work_file_links(project TEXT NOT NULL,event_id TEXT NOT NULL,checkout_key TEXT NOT NULL,relative_path TEXT NOT NULL,path_key TEXT NOT NULL,relation TEXT NOT NULL,version TEXT NOT NULL,PRIMARY KEY(project,event_id,checkout_key,path_key,relation))",
        "CREATE INDEX IF NOT EXISTS work_files_target ON work_file_links(project,checkout_key,path_key,event_id)",
        "CREATE TABLE IF NOT EXISTS work_file_hints(project TEXT NOT NULL,event_id TEXT NOT NULL,checkout_key TEXT NOT NULL,path_key TEXT NOT NULL,context_task_key TEXT NOT NULL,session_epoch INTEGER NOT NULL,generation INTEGER NOT NULL,created REAL NOT NULL,PRIMARY KEY(project,event_id,checkout_key,path_key))",
        "CREATE TABLE IF NOT EXISTS work_exposures(project TEXT NOT NULL,conversation TEXT NOT NULL,agent TEXT NOT NULL,memory_id TEXT NOT NULL,revision INTEGER NOT NULL,source_version TEXT NOT NULL,context_epoch INTEGER NOT NULL,task_key TEXT NOT NULL,delivery TEXT NOT NULL,method TEXT NOT NULL,created REAL NOT NULL,file_state TEXT,PRIMARY KEY(project,conversation,agent,memory_id))",
    ):
        runtime.db.execute(sql)
    if "file_state" not in {row[1] for row in runtime.db.execute("PRAGMA table_info(work_exposures)")}:
        runtime.db.execute("ALTER TABLE work_exposures ADD COLUMN file_state TEXT")
    runtime.db.execute("CREATE TABLE IF NOT EXISTS work_index_state(id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER NOT NULL)")
    runtime.db.execute("CREATE TABLE IF NOT EXISTS work_index_pending(project TEXT NOT NULL,memory_id TEXT NOT NULL,PRIMARY KEY(project,memory_id))")
    state = runtime.db.execute("SELECT version FROM work_index_state WHERE id=1").fetchone()
    if state is None or state[0] != WORK_INDEX_VERSION:
        # Enqueue identities only; large evidence bodies are rebuilt in small writer batches.
        runtime.db.execute("INSERT OR IGNORE INTO work_index_pending SELECT project,id FROM work_memories")
        runtime.db.execute("INSERT INTO work_index_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version",
                           (WORK_INDEX_VERSION,))
    from .work_recovery import install
    install(runtime)
    from .work_file_diagnostics import install as install_diagnostics
    install_diagnostics(runtime)
    runtime.db.execute("CREATE TABLE IF NOT EXISTS work_file_check_schedule("
        "project TEXT NOT NULL,conversation TEXT NOT NULL,agent TEXT NOT NULL,memory_id TEXT NOT NULL,"
        "last_checked REAL NOT NULL DEFAULT 0,primary_checkout TEXT,file_states TEXT NOT NULL DEFAULT '{}',uncertainty_token TEXT,"
        "PRIMARY KEY(project,conversation,agent,memory_id))")


def _config(runtime):
    return dict(WORK_MEMORY_DEFAULTS, **runtime.config.get("work_memory", {}))


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _budget(value, low=512, high=20000):
    from .runtime import ContractError
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ContractError(f"max_chars must be {low}..{high}")
    return value


@contextmanager
def _snapshot(runtime):
    owned = not runtime.db.in_transaction
    if owned:
        runtime.db.execute("BEGIN")
    try:
        yield
    finally:
        if owned:
            runtime.db.rollback()


@contextmanager
def _write_snapshot(runtime):
    if runtime.db.in_transaction:
        yield
    else:
        with runtime.transaction():
            yield


def _work_payload(raw, stored):
    from .event_capture import ToolCapture
    from .runtime import clean

    if isinstance(raw, ToolCapture):
        return raw.cleaned
    return clean(raw) if isinstance(raw, dict) else stored


def _tool(payload):
    native = payload.get("toolCall")
    native = native if isinstance(native, dict) else {}
    name = payload.get("tool_name", native.get("name", ""))
    return name if isinstance(name, str) else "", payload.get("tool_input", native.get("args", {}))


def _learning_tool(name):
    name = str(name).lower()
    return ("agent_learning" in name or "agent-learning" in name
            or name.startswith("mcp__learning__"))


def _verification(name, args):
    if any(term in name.lower() for term in ("test", "build", "compile", "verify", "validate")):
        return True
    command = args.get("command", args.get("cmd", args.get("CommandLine", ""))) if isinstance(args, dict) else ""
    return bool(isinstance(command, str) and re.match(
        r"\s*(?:pytest\b|python(?:\.exe|[0-9.]*)?\s+(?:-B\s+)?-m\s+(?:unittest|pytest)\b|"
        r"npm\s+(?:test|run\s+(?:test|build))\b|cargo\s+(?:test|build|check)\b|"
        r"dotnet\s+(?:test|build)\b|cmake\s+--build\b)", command, re.I))


def _correction(text):
    return bool(isinstance(text, str) and re.match(
        r"\s*(?:不对|不是|纠正|更正|我说的是|你理解错|实际上|correction\b|actually\b|that's wrong\b)", text, re.I))


def _metadata_only_write(body):
    """Recognize only known write acknowledgements, not arbitrary tool output."""
    if body.get("type") != "file_change":
        return False
    text = body.get("summary", "")
    try:
        response = json.loads(text)
    except (ValueError, TypeError):
        response = text
    if isinstance(response, str):
        # Known patch acknowledgements are strings on several hosts. Require
        # the whole visible result to contain only the success envelope and
        # changed paths: warnings, errors and substantive explanations stay.
        from .work_notice_delivery import patch_receipt_text
        coverage = body.get("coverage", {})
        return bool(isinstance(coverage, dict) and patch_receipt_text(response)
                    and not coverage.get("truncated") and coverage.get("full_original_available") is not False)
    if not isinstance(response, dict) or not response:
        return False
    if any(key in response and response[key] is not True for key in ("written", "success")):
        return False
    if "exit_code" in response and (type(response["exit_code"]) is not int or response["exit_code"] != 0):
        return False
    if any(key in response and (type(response[key]) is not int or response[key] < 0)
           for key in ("chars", "bytes", "size")):
        return False
    if any(key in response and (not isinstance(response[key], str)
                               or re.fullmatch(r"[0-9a-fA-F]{16,128}", response[key]) is None)
           for key in ("sha256", "hash")):
        return False
    if any(key in response and type(response[key]) is not bool for key in ("created", "updated")):
        return False
    metadata = {"path", "file_path", "written", "success", "exit_code", "chars", "bytes",
                "size", "sha256", "hash", "encoding", "created", "updated"}
    return (set(response) <= metadata and all(not isinstance(value, (dict, list)) for value in response.values())
            and (response.get("written") is True or response.get("success") is True))


def _work_display_title(body, files):
    """Describe a known file observation without rewriting the source or its grade."""
    title = body.get("title", "")
    if body.get("type") != "file_change":
        return title
    generated = re.fullmatch(r"([\w./:-]+): (?:unknown|running|reported|call_completed|succeeded)", title)
    if generated is None:
        return title
    tool = re.split(r"__|[./:]", generated[1].casefold())[-1]
    if tool not in {"apply_patch", "write", "write_file", "write_to_file", "writefile",
                    "edit", "edit_file", "editfile", "replace_file_content", "multi_replace_file_content",
                    "create_file"} and not _metadata_only_write(body):
        return title
    paths = list(dict.fromkeys(file["relative_path"] for file in files
        if file.get("relation") == "write_target" and isinstance(file.get("relative_path"), str)))
    if not paths:
        return title
    # The source outcome remains in state; a path association does not prove
    # that a write succeeded, the solution is correct or the user accepted it.
    suffix = f"（另{len(paths) - 1}个文件）" if len(paths) > 1 else ""
    return "文件操作记录：" + paths[0][:160 - len("文件操作记录：") - len(suffix)] + suffix


def _write_receipt_query(plan):
    """Keep acknowledgements discoverable when the user explicitly asks for them."""
    text = plan["meaningful"].casefold().replace("\\", "/")
    marker_text = text
    # A filename such as receipt_notes.py or archive/回执.md is an identity,
    # not a request to prefer acknowledgement records.
    for anchor in plan["exact_anchors"]:
        marker_text = marker_text.replace(anchor, " ")
    if "回执" in marker_text or re.search(
            r"\b(?:receipts?|ack|acknowledg(?:e)?ments?)\b", marker_text):
        return True
    # Fault descriptions remain requests for explanatory evidence. An explicit
    # receipt marker above still permits "the successful receipt before failure".
    if re.search(r"失败|故障|错误|异常|崩溃|报错|原因|导致|损坏|死锁|回滚|丢失|"
                 r"\b(?:fail(?:ed|ure|ing)?|errors?|crash(?:ed|es)?|bugs?|why|cause[ds]?|"
                 r"exceptions?|broken|regressions?|corrupt(?:ed|ion)?|deadlock|timeout)\b", text):
        return False
    bare = re.sub(r"\b(?:show|find|list|latest|last|recent|the|me|please)\b|"
                  r"查看|查询|查找|最近|最新|一次|一个|的|查|看", " ", text)
    bare = re.sub(r"[\s。.!！?？,，;；:：`]+", "", bare)
    if bare in {"apply_patch", "patch", "补丁", "write_file", "writefile", "edit_file", "editfile"}:
        return True
    return bool(re.search(r"(?:apply_patch|patch|补丁|写入|write).{0,32}"
                          r"(?:成功|success(?:ful(?:ly)?)?).{0,24}(?:输出|回包|output|result)", text))


def _constraint_request(text):
    return has_constraint(text) or data_preservation_order(text)


def _work_priority(body):
    kind = body.get("type")
    if kind == "user_correction" or kind == "user_request" and _constraint_request(body.get("summary", "")):
        return 4
    return {"public_summary": 3, "work_summary": 3, "verification": 2, "tool_failure": 2,
            "file_change": 1}.get(kind, 0)


# A one-off division of labour is not a project rule. Restrict this to
# positive directions, not prohibitions on branching or routine Git advice.
_TEMPORARY_ASSIGNMENT = re.compile(
    r"(?:你(?:这边)?(?:来|去)?|单独|另外|本轮|这次|本次)(?:请|先|再)?"
    r"(?:新?建|创建|开|另开|做|用|切到)(?:一?[个条])?(?:新|独立)(?:的)?分支|"
    r"(?:另开|另建|单独建|单独开)(?:一?[个条])?分支|"
    r"(?:这次|这轮|本轮|本次|你这边)(?:请|你|先|就|可以|暂时){0,3}(?:只负责|负责推进|单独推进|不用遵守|跳过审批)|"
    r"(?:你)?不要(?:影响|干扰)(?:其他|其它)(?:执行者|模块|同事|人的工作).{0,64}"
    r"(?:另行|独立推进|单独推进)|"
    r"\b(?:for this (?:run|task|turn|round)|this time),?\s+(?:you (?:can |should )?)?(?:please )?"
    r"(?:(?:use|create|start|work (?:in|on)) (?:a |an )?(?:new|separate|independent) (?:branch|worktree)|"
    r"skip (?:the )?review|work independently|only handle)\b", re.I)
_STANDING_INSTRUCTION = re.compile(
    r"今后|以后|每次|每个任务|一律|始终|长期|如果|仅当|除非|"
    r"(?:不得|不要|不能|禁止|不准|不许|不允许|请勿|切勿|别)[^，,。；;\n]{0,24}(?:另|单独|独立)(?:开|建|新建|创建|推进)|"
    r"\b(?:always|every time|for every|whenever|if|unless|only when|standing policy)\b", re.I)


class _WorkReader(NamedTuple):
    binding: tuple
    checkout: str | None
    compact: bool
    recovery_stage: int | None = None
    protect_preview: bool = False

    def prior_task(self, row, body):
        conversation, agent, task, _, assignment = self.binding
        return bool(self.checkout and task and not agent and not assignment and self.recovery_stage
                    and row["workspace_key"] == self.checkout and row["conversation"] == conversation
                    and not row["agent"] and not body.get("assignment_id")
                    and row["task_id"] and row["task_id"] != task)

    def snapshot_stage(self, row, body):
        if not self.prior_task(row, body):
            return None
        from .compact_progress import earlier_snapshot
        return earlier_snapshot(body, self.recovery_stage)

    def owns(self, row, body):
        _, agent, task, revision, assignment = self.binding
        return bool(self.checkout and row["workspace_key"] == self.checkout
                    and task and revision is not None and (not agent or assignment)
                    and (row["conversation"], row["agent"], row["task_id"], row["task_revision"],
                         body.get("assignment_id")) == self.binding)


# A later summarization job does not make its evidence recent. Only derived
# summaries need the source lookup; ordinary events carry the capture time.
_BACKGROUND_SQL = """CASE
    WHEN m.event_id IS NOT NULL AND m.created>? THEN 0
    WHEN m.conversation=? AND m.agent IS ? AND m.task_id=? AND m.task_revision=?
        AND json_extract(m.body,'$.assignment_id') IS ? THEN 0
    WHEN json_extract(m.body,'$.type') NOT IN ('public_summary','work_summary') THEN 0
    WHEN m.created<=? THEN 1
    ELSE NOT EXISTS (
        SELECT 1 FROM work_memory_sources s JOIN events e ON e.project=s.project AND e.id=s.event_id
        WHERE s.project=m.project AND s.memory_id=m.id AND e.created>?)
    END AS history_only"""


def _history_pointer(item, stage=None):
    # Public titles can contain the first line of the old answer verbatim.
    if stage:
        item["_history_stage"] = stage
    title = f"第{stage}阶段进度（历史记录，需核对现状）" if stage else "早期工作记录，需核对现状"
    item.update(reference_status="historical", title=title, summary="")


def _request_history_topic(query):
    """Recognize an explicit request for prior wording, not the history feature."""
    if not re.search(r"(?:之前|以前|先前|上次|当时).{0,40}(?:提问|问题|要求|需求|原话|问过|说过)|"
                     r"历史(?:用户)?(?:提问|问题|要求|需求|原话)|"
                     r"(?:我|用户).{0,8}(?:提过|问过|说过)|(?:用户|提问|需求)(?:的)?原话|"
                     r"\bwhat\s+(?:did|had)\s+(?:i|the user)\s+(?:ask|request|say)\b|"
                     r"\b(?:previous|earlier|original|past|historical)\s+(?:user\s+)?(?:requests?|requirements?|questions?|prompts?|wording)\b|"
                     r"\b(?:user|my)\s+(?:exact|original)\s+(?:words|wording)\b", query, re.I):
        return None
    # Remove only the now-explicit retrieval framing. The usual exact identity
    # and topic gates still run against what remains; no broad recent-history
    # fallback is inferred when that topic is empty.
    topic = re.sub(r"查看|查询|查找|找出|检索|回顾|回看|之前|以前|先前|上次|当时|历史|"
                   r"提问|问题|要求|需求|原话|问过|说过|提过|用户|是什么|说的|问的|我的|我|的", " ", query)
    return re.sub(r"\b(?:what|did|had|i|the|user|my|ask|asked|request(?:s|ed)?|say|said|find|show|"
                  r"look|up|about|previous|earlier|original|past|historical|requirements?|questions?|prompts?|"
                  r"wording|words|exact)\b", " ", topic, flags=re.I).strip()


_REQUEST_TOPIC_EXCLUSION = re.compile(
    r"^\s*(?:(?:(?:prior|previous|old) task|上个任务|上一轮|之前的任务)\s*[:：]\s*)?"
    r"(?:请\s*)?(?:(?:忽略|跳过|不(?:要|用|必)(?:处理|排查|分析|修复|调查))\s*|"
    r"(?:please\s+)?(?:ignore|skip|(?:do not|don't)\s+(?:address|investigate|analy[sz]e|fix|resolve))\s+)", re.I)


def _request_excludes_anchor(text, anchors):
    """An archived direction to skip an issue cannot answer a new request for it."""
    from .knowledge_index import match_terms
    for clause in re.split(r"[。；;!?！？,，\n]|(?<=\.)\s+", text):
        directive = _REQUEST_TOPIC_EXCLUSION.match(clause)
        if directive and anchors.intersection(match_terms(clause[directive.end():])):
            return True
    return False


def _request_question(text):
    return bool("?" in text or "？" in text
        or re.search(r"是否|能否|怎样|怎么|如何|为什么|是不是|有没有|可不可以|能不能|吗[。！!]?\Z", text)
        or (re.match(r"\W*(?:what|why|how|where|when|who|can|could|would|should|must|is|are|do|does|did)\b",
                     text, re.I) and not data_preservation_order(text, leading=True)))


def _request_numeric_tolerance(text):
    return bool(re.search(r"\d", text) and re.search(
        r"也没事|也可以|可接受|能接受|就行|即可|不要求|无需达到|"
        r"\b(?:acceptable|tolerat(?:e|ed)|is okay|is fine|at least|at most)\b", text, re.I))


def _request_statement_parts(text):
    """Keep a question whole before considering its comma-separated clauses."""
    for sentence in re.split(r"(?<=[。！？?!;；])|(?<=\.)\s+|\n", text):
        sentence = sentence.strip()
        if _request_question(sentence):
            continue
        # Numeric acceptance can span commas. Other statements are inspected
        # by clause so a question following an action cannot supply a fact.
        if _request_numeric_tolerance(sentence):
            yield sentence
        else:
            yield from re.split(r"[，,]", sentence)


def _request_has_context(text):
    """Keep observable facts and directives, not unanswered questions as facts.

    This only selects existing user records for automatic reference. It neither
    judges the statement true nor changes its reported evidence level.
    """
    from .continuation import is_continuation_query, strip_confirmation
    # A resumed/confirmed action is navigation, not a reusable project fact.
    # Test the complete request before splitting: a bare completed restart is
    # still an observable status, but "already restarted, continue" is not.
    if is_continuation_query(text):
        return False
    for part in _request_statement_parts(text):
        part = strip_confirmation(part.strip())
        if not part:
            continue
        if is_continuation_query(part):
            continue
        if _request_question(part):
            continue
        if _constraint_request(part) or _correction(part):
            return True
        # Explicit numeric acceptance/tolerance remains a useful requirement
        # even when phrased as an imperative (e.g. "less than 10% is okay").
        if _request_numeric_tolerance(part):
            return True
        if re.match(r"(?:请|帮我|帮忙|继续|接着|先|再|重新|检查|查看|分析|修复|优化|实现|完成|执行|"
                    r"我想|我要|我们想|我们需要|对.{0,80}(?:分析|检查|修复|优化))|"
                    r"(?:please|investigate|check|inspect|analy[sz]e|fix|repair|improve|implement|show|find)\b", part, re.I):
            continue
        if re.search(r"是|为|有|包含|采用|使用|默认|位于|返回|报错|失败|成功|支持|已|尚未|还没|只有|属于|导致|由于|发现|结论|结果|"
                     r"\b(?:is|are|was|were|has|have|uses|used|runs|returns|failed|passed|because|supports|defaults|located)\b", part, re.I):
            return True
    return False


def _work_version_applicable(body, query, workspace, *, handoff=False):
    """Version conditions use complete original summaries, never short previews."""
    if not query:
        return True
    if not handoff:
        from .knowledge_index import _named_query
        from .solution_scope import scope_conflict, work_declaration
        declared = work_declaration(body)
        if declared and scope_conflict(declared, _named_query(query)):
            return False
    from .knowledge_applicability import automatic_applicability, automatic_version_usable, project_environment
    coverage = body.get("coverage", {})
    comparison = {"title": body.get("title", ""), "content": body.get("summary", ""), "category": "project",
                  "content_complete": not coverage.get("truncated") and coverage.get("segments", 1) == 1}
    return automatic_version_usable(automatic_applicability(comparison, project_environment(workspace), query=query))


def _work_conclusion_upgrade_eligible(item, query, max_chars):
    """Extra summary space requires healthy sources and fully observed files."""
    # A delivered file reminder updates exposure state, not the source's
    # captured file version. It cannot make an old conclusion healthy again.
    files = item.get("files", [])
    return (type(max_chars) is int and 80 < max_chars <= 240
            and query is not None and item.get("reference_role") != "task_handoff"
            and item.get("reference_status") != "historical"
            and item.get("state") in {"reported", "model_reported", "succeeded"}
            and item.get("automatic_eligible", True)
            and not item.get("source_changed") and not item.get("file_state_changed")
            and not item.get("candidate_reference_risk") and not item.get("file_projection_incomplete")
            and item.get("files_count") == len(files)
            and all(file.get("version_changed") is False
                    and file.get("version", {}).get("status") == "stat_observed"
                    and file.get("current_version", {}).get("status") == "stat_observed" for file in files))


def _complete_request_label(body, item):
    """Only an intact, single user projection can replace its generated duplicate title."""
    kind = body.get("type")
    if kind not in {"user_request", "user_correction"}:
        return None
    text = body.get("summary")
    coverage = body.get("coverage")
    if (not isinstance(text, str) or not text.strip() or len(text) > 80 or text != item.get("summary")
            or not isinstance(coverage, dict) or coverage.get("truncated") is not False
            or coverage.get("full_original_available") is not True or coverage.get("segments", 1) != 1
            or item.get("completion") != "complete" or item.get("state") != "reported"
            or item.get("validation_level") != "reported" or not item.get("automatic_eligible", True)
            or item.get("files_count") != 0 or item.get("reference_status") or item.get("reference_role")
            or item.get("source_changed") or item.get("file_state_changed") or item.get("_pending_source_risk")):
        return None
    # Older projections may only carry the restriction in native field metadata.
    host = coverage.get("host", {})
    if not isinstance(host, dict):
        return None
    for key in ("lastUserInput", "prompt"):
        field = host.get(key, {})
        if (not isinstance(field, dict) or field.get("truncated") or field.get("available") is False
                or field.get("full_original_available") is False):
            return None
    label = "用户更正" if kind == "user_correction" else "用户要求"
    if item.get("title") == label + "：" + text.strip().splitlines()[0]:
        return label + "（完整摘要）"
    return None


def _work_conclusion_preview(text, query, max_chars):
    """Return a whole relevant conclusion, empty if unsafe, or None if unlabelled."""
    from .knowledge_index import normalized_query_plan
    from .knowledge_excerpt import conclusion_projection
    projected = conclusion_projection(text, max_chars)
    if projected is not None:
        query_terms = normalized_query_plan(query)["terms"]
        if projected[0] and query_terms and not any(word.casefold() in projected[0].casefold() for word in query_terms):
            return ""
        return projected[0]
    return None


def _work_preview(text, query, max_chars=80, *, _plan=None):
    """Select a bounded original-text excerpt; never synthesize a conclusion."""
    from .knowledge_index import normalized_query_plan
    if len(text) <= max_chars:
        return text
    projected = _work_conclusion_preview(text, query, max_chars)
    if projected is not None:
        return projected
    plan = _plan or normalized_query_plan(query)
    terms = [word for word in plan["terms"] if len(word) > 1]
    lowered = text.casefold()
    positions = [(lowered.find(word.casefold()), len(word)) for word in terms if word.casefold() in lowered]
    if not positions:
        return text[:max_chars]
    position, _ = max(positions, key=lambda item: item[1])
    line_start = text.rfind("\n", 0, position) + 1
    start = line_start if position - line_start < 24 else max(0, position - 16)
    return ("…" if start else "") + text[start:start + max_chars - int(bool(start))]


def _public_boundary(row, body):
    keys = ("project", "workspace_key", "conversation", "agent", "task_id", "task_revision")
    return tuple(row[key] for key in keys) + (body.get("assignment_id"),)


def _title_only_continuation(body, terms):
    """Later segments inherit the opening title, even across topic changes."""
    from .knowledge_index import match_terms
    coverage = body.get("coverage")
    index = coverage.get("segment") if isinstance(coverage, dict) else None
    return (body.get("type") == "public_summary" and type(index) is int and index > 0
            and not terms.intersection(match_terms(body["summary"])))


def _same_delivery_preview(first, second, query):
    """Only collapse a clipped delivery and its matching first or last segment."""
    (row, body), (segment, part) = first, second
    parent = body.get("public_message_id")
    if row["event_id"] != parent:
        (row, body), (segment, part) = second, first
    coverage = part.get("coverage")
    if not isinstance(coverage, dict):
        return False
    index, count = coverage.get("segment"), coverage.get("segments")
    if (not parent or row["event_id"] != parent or segment["event_id"] == parent
            or part.get("public_message_id") != parent or type(index) is not int
            or type(count) is not int or count <= 1 or index not in (0, count - 1)
            or _public_boundary(row, body) != _public_boundary(segment, part)
            or any(body.get(k) != part.get(k) for k in ("task_write_version", "completion", "validation_level"))):
        return False
    # Matching source edges alone do not imply the same focused excerpt or
    # labelled conclusion. Check both presentation budgets before freeing a slot.
    left, right = body["summary"], part["summary"]
    edge = slice(0, 240) if index == 0 else slice(-240, None)
    return (len(left) >= 240 and left[edge] == right[edge]
            and all(_work_preview(left, query, size) == _work_preview(right, query, size) for size in (80, 240)))


def _complete_heads(rows):
    """Local clipping has a separate opening segment. Missing host text does not."""
    heads = {}
    for row in rows:
        part = _body_projection(row)
        coverage = part.get("coverage", {})
        if (part.get("type") == "public_summary" and coverage.get("segment") == 0
                and not coverage.get("truncated") and coverage.get("full_original_available")):
            heads[part.get("public_message_id")] = (row, part)
    return heads


def _task_key(task_state):
    state = task_state or {}
    if not isinstance(state, dict):
        return _json(state)
    return _json({key: state.get(key) for key in ("id", "revision", "write_version", "assignment_id")})


def _exposure_task_key(task_state):
    """Display identity follows the task contract, not a progress write fence."""
    state = task_state or {}
    if not isinstance(state, dict):
        return _json(state)
    return _json({key: state.get(key) for key in ("id", "revision", "assignment_id")})


def _same_exposure_task(previous_key, task_state):
    # Older receipts include write_version. Ignore only that display field;
    # permission checks and file hints keep the complete _task_key contract.
    try:
        previous = json.loads(previous_key)
    except (TypeError, ValueError):
        return False
    return isinstance(previous, dict) and _exposure_task_key(previous) == _exposure_task_key(task_state)


def _file_named(path, query):
    name = path.rsplit("/", 1)[-1].casefold()
    return bool(name and name in query and re.search(
        r"(?<![a-z0-9_.-])" + re.escape(name) + r"(?![a-z0-9_-]|\.[a-z0-9])", query))


def _shown_task_id(row):
    shown = json.loads(row["shown_task"])
    task_id = shown.get("id") if isinstance(shown, dict) else None
    return task_id if isinstance(task_id, str) and task_id else None


def _retained_gap(stored, unresolved, primary):
    """A missing or broken schedule is not evidence of an old, stable gap."""
    if not unresolved or stored.get("primary_checkout") != primary:
        return False
    try:
        saved = json.loads(stored.get("file_states"))
    except (ValueError, TypeError):
        return False
    # Only the exact unresolved paths retained by the prior Hook qualify.
    # A damaged schedule, new gap or changed fingerprint must still surface.
    return (isinstance(saved, dict) and len(saved) <= WORK_EXPOSURE_FILE_CHECK_LIMIT
            and all(saved.get("legacy:" + path) == {"status": "unknown", "fingerprint": version}
                    for path, version in unresolved.items()))


def _older_hook_gap(row, stored, unresolved, primary, task_id):
    """A pre-upgrade token is only a relevance hint, never a delivery receipt."""
    if (row["shown_method"] != "hook" or row["task_id"] == task_id
            or not re.fullmatch(r"[0-9a-f]{64}", stored["uncertainty_token"])):
        return False
    try:
        prior_id = _shown_task_id(row)
    except (ValueError, TypeError):
        return False
    return bool(prior_id and prior_id != task_id and _retained_gap(stored, unresolved, primary))


def _gap_in_focus(paths, focus_paths, query):
    names = {key.rsplit("/", 1)[-1].split(":")[-1].casefold() for key in focus_paths}
    return any(path.rsplit("/", 1)[-1].casefold() in names or _file_named(path, query) for path in paths)


def _retained_summary_gap(item, row, stored, unresolved, primary, focus_id):
    """A stable legacy gap on an old automatic summary, independent of known files."""
    from .work_notice_delivery import identity_receipt
    if (not focus_id or not primary or not row["task_id"] or row["task_id"] == focus_id
            or row["shown_method"] != "hook" or row["shown_delivery"] != "persistent"
            or row["workspace_key"] != primary or item["type"] != "work_summary"
            or item["state"] != "model_reported" or item["validation_level"] != "model_reported"
            or item["completion"] != "complete" or item["source_version"] != row["shown_version"]
            or any(item.get(k) for k in ("source_changed", "_source_risk_kind",
                "_unseen_file_paths", "file_projection_incomplete", "file_state_restored",
                "candidate_reference_risk", "published_knowledge_risk", "pending_counterexample_count"))):
        return False
    prior = stored.get("uncertainty_token")
    if prior is not None:
        previous = identity_receipt(prior)
        current = identity_receipt(item.get("_uncertainty_token"))
        if not previous or not current or previous[0] != current[0] or primary not in previous[3]:
            return False  # Changed fingerprints and damaged receipts need their own check.
    return _retained_gap(stored, unresolved, primary)


def _passive_old_gap(item, row, focus_id):
    """Only an older task's unconfirmed write may wait across a compaction."""
    return (bool(row["task_id"]) and row["task_id"] != focus_id
            and item.get("task_binding_known") is True and item.get("completion") == "complete"
            and item.get("type") == "file_change" and item.get("state") == "unknown"
            and item.get("validation_level") == "tool_observed"
            and not any(item.get(key) for key in ("_source_risk_kind", "file_state_restored", "_unseen_file_paths",
                    "pending_counterexample_count", "candidate_reference_risk", "published_knowledge_risk")))


def _only_retained_companions(item, unresolved, primary):
    """An automatic lookup on the known path must not replay a just-shown warning."""
    unseen = set(item.get("_unseen_file_paths", ()))
    if not unresolved or not unseen or not primary or item.get("source_files_unverified"):
        return False
    # No new file, restoration, metadata drift or partial projection. We
    # still do not know the original checkout of the legacy companions.
    files = item.get("files", ())
    if len(files) != item.get("files_count", len(files)) or len(files) != len(item["file_state"]):
        return False
    changed = False
    for file in files:
        path = file.get("relative_path")
        if (file.get("checkout_key") != primary or file.get("version_unverified")
                or file.get("current_version", {}).get("status") != "stat_observed"
                or path not in item["file_state"]):
            return False
        if path in unseen:
            if file.get("version_changed") is not False or unresolved.get(path) != item["file_state"][path]:
                return False
            unseen.remove(path)
        elif file.get("version_changed") is True:
            changed = True
    return changed and not unseen


def _identity_reminder(item, row, stored, unresolved, scope, *, focus_id, focus_paths, query):
    """Remember a warning, never treat an unresolved path as a verified file.

    A receipt only acknowledges a displayed gap. Passive reminders from
    other tasks wait until the file is relevant. A basename match can
    re-arm a warning but cannot grant a checkout identity.
    """
    from .runtime import digest
    from .work_notice_delivery import identity_receipt
    task, session, epoch, primary, host = scope
    source = [item["memory_id"], item["revision"], item["source_version"], unresolved]
    task_key = digest(task)
    prior = stored.get("uncertainty_token")
    if not focus_id or not primary:
        # Ephemeral, taskless and subagent deliveries retain v1.
        prefix = "identity:" + digest([session, primary, *source]) + ":"
        item["_uncertainty_token"] = prefix + task_key + ":" + str(epoch)
        return prior == item["_uncertainty_token"]
    facts = digest([host, session, *source])
    item["_uncertainty_token"] = f"identity:v2:{facts}:{task_key}:{epoch}:{primary}"
    receipt = identity_receipt(prior)
    if receipt is None:
        if not isinstance(prior, str) or prior.startswith("identity:v2:"):
            return False
        # A v1 receipt is specific to one observer, even after an upgrade.
        prefix = "identity:" + digest([session, primary, *source]) + ":"
        if prior.startswith(prefix):
            if not re.fullmatch(r"[0-9a-f]{64}:[0-9]{1,19}", prior[len(prefix):]):
                return False
            if prior.startswith(prefix + task_key + ":"):
                return prior == prefix + task_key + ":" + str(epoch)
        elif not _older_hook_gap(row, stored, unresolved, primary, focus_id):
            return False
    else:
        old_facts, old_task, old_epoch, views = receipt
        if old_facts != facts:
            return False
        if old_task == task_key:
            if old_epoch == str(epoch) and primary in views:
                return True
            if not unresolved or not _passive_old_gap(item, row, focus_id):
                return False
    if item.get("_source_risk_kind") or item.get("pending_counterexample_count"):
        return False
    # A new revision of this task changes the contract. Only genuinely
    # older, unconfirmed writes can wait for focus across that boundary.
    try:
        if _shown_task_id(row) == focus_id and not _passive_old_gap(item, row, focus_id):
            return False
    except (ValueError, TypeError):
        return False
    return not _gap_in_focus(unresolved, focus_paths, query)


def _passive_foreign_write(row, item, focus_id, observer, paths, query):
    """Neither an inherited prompt nor a topic match reopens an unrelated old checkout."""
    from .work_notice_delivery import outside_workspace_only
    return (focus_id and observer and query is not None and not item.get("source_changed")
            and _passive_old_gap(item, row, focus_id) and not item.get("file_projection_incomplete")
            and row["workspace_key"] != observer and outside_workspace_only(item)
            and all(f["checkout_key"] == row["workspace_key"] and _file_focus_key(f) not in paths
                    and not _file_named(f["relative_path"], query) for f in item["files"]))


def _defer_scratch_notice(row, item, task, previous, focus_paths, query, gate):
    """Match the displayed task, checkout and source before consulting its write history."""
    from .work_notice_delivery import scratch_target
    file = scratch_target(item)
    if (not file or task["status"] != "active" or row["shown_method"] != "hook"
            or row["shown_delivery"] != "persistent" or row["workspace_key"] != gate.observer_checkout
            or row["conversation"] != gate.conversation or row["agent"] is not None
            or row["task_id"] != task["id"] or row["task_revision"] != task["revision"]
            or item.get("source_event_refs") != [row["event_id"]] or len(previous) != 1
            or not gate.observer_checkout or file.get("checkout_key") != gate.observer_checkout):
        return False
    path = file["relative_path"]
    if (path not in previous or item["_previous_file_status"].get(path) != "stat_observed"
            or _file_focus_key(file) in focus_paths or _file_named(path, query)
            or not _same_exposure_task(row["shown_task"], task)):
        return False
    return gate.defer_scratch(path, previous[path], task, row["event_id"])


def _unrelated_prior_notice(row, item, task_id, focus_paths, query, *, repeated_summary=False,
                            task=None, observer=None, previous_checkout=None, fresh_query=None):
    """Keep passive file changes pending for a task that actually uses the source."""
    from .work_notice_delivery import file_notice, outside_workspace_only, SOURCE_RISK_KINDS
    if not task_id:
        return False
    # Leaving a checkout does not establish a file change. A manual expansion
    # of the warning also cannot turn it into a change in the new checkout.
    files = item.get("files") or []
    outside = (item.get("type") == "file_change" and item.get("state") == "unknown"
        and item.get("validation_level") == "tool_observed" and row["task_id"]
        and not item.get("source_changed") and item.get("_source_risk_kind") not in SOURCE_RISK_KINDS
        and not any(item.get(k) for k in ("candidate_reference_risk", "published_knowledge_risk",
                                          "pending_counterexample_count", "file_state_restored"))
        and outside_workspace_only(item))
    if row["task_id"] == task_id:
        # A task can continue in a second worktree. Defer only automatic
        # observations verified in their own former primary. Losing a linked
        # root inside the same checkout is still a real availability warning.
        if (not outside or not task or not observer or not previous_checkout or observer == previous_checkout
                or row["shown_method"] != "hook" or row["shown_delivery"] != "persistent"
                or row["workspace_key"] != previous_checkout or row["task_revision"] != task["revision"]
                or not _same_exposure_task(row["shown_task"], task)
                or not all(f.get("checkout_key") == previous_checkout
                           and item["_previous_file_status"].get(_file_focus_key(f)) == "stat_observed"
                           for f in files)):
            return False
    if not outside and row["shown_method"] != "hook":
        return False
    if not outside and not repeated_summary and (item.get("type") != "file_change" or item.get("state") != "unknown"
            or item.get("validation_level") != "tool_observed" or not file_notice(item)
            or not item.get("file_observation", {}).get("complete")
            or set(item["_changed_file_paths"]) != set(item["_metadata_changed_file_paths"])):
        return False
    try:
        prior_id = _shown_task_id(row)
    except (ValueError, TypeError):
        return False
    if outside and observer and row["task_id"] != task_id:
        # Loss of a linked root still needs a real availability warning.
        return _passive_foreign_write(row, item, task_id, observer, focus_paths,
                                      fresh_query if fresh_query is not None else query)
    if not outside and (not prior_id or prior_id == task_id):
        return False
    for file in item["files"]:
        if _file_focus_key(file) in focus_paths or _file_named(file["relative_path"], query):
            return False
    return True


class WorkMemoryMixin:
    def _work_verification_source(self, project, event, payload, raw, name):
        """Classify a missing-input callback using only matching recorded attempts."""
        if not name or not event.get("operation"):
            return None
        for data in (payload, raw):
            native = data.get("toolCall")
            if "tool_input" in data or isinstance(native, dict) and "args" in native:
                return None
        rows = self.db.execute(
            "SELECT id,payload FROM events WHERE project=? AND operation=? AND type='PreToolUse' "
            "AND conversation=? AND agent IS ? AND task_id IS ? AND task_revision IS ? "
            "AND task_write_version IS ? AND execution_epoch IS ? AND assignment_id IS ? "
            "AND json_extract(payload,'$.host_epoch') IS ? "
            "AND rowid<(SELECT rowid FROM events WHERE id=?) ORDER BY rowid DESC LIMIT 3",
            (project, event["operation"], event["conversation"], event.get("agent"), event.get("task_id"),
             event.get("task_revision"), event.get("task_write_version"), event.get("execution_epoch"),
             event.get("assignment_id"), payload.get("host_epoch"), event["id"])).fetchall()
        if not rows or len(rows) >= 3:
            return None
        attempts = [_tool(json.loads(row["payload"])) for row in rows]
        if any(tool != name for tool, _ in attempts) or len({_json(args) for _, args in attempts}) != 1:
            return None
        return rows[0]["id"] if _verification(*attempts[0]) else None

    def _work_file_projection(self, project, event, workspace, *, raw=None, observe_version=True):
        """Bounded file observations made once at the original callback boundary."""
        from .event_capture import ToolCapture
        from .runtime import ContractError
        from .tool_event_input import logical_payload
        from .work_file_diagnostics import observe_event, targetless_probe

        probe = raw.file_probe if observe_version and isinstance(raw, ToolCapture) else None
        if probe is not None:
            args = _tool(raw.cleaned)[1]
            # An inputless Post may inherit a matching Pre's file target.
            if (probe[2] or event["type"] != "PostToolUse" or args) and (
                    targetless_probe(probe, args) or probe[0] == file_workspace_roots(self, project, workspace)):
                return probe[2]
        payload = json.loads(logical_payload(self.db, project, event["id"], event["payload"]))
        raw = _work_payload(raw, payload)
        name, args = _tool(raw)
        stored_name, stored_args = _tool(payload)
        if _learning_tool(name or stored_name):
            return []
        # Plain public text has no file targets. In particular, a large Stop
        # can create 55 segments under one writer. Keep checking checkout
        # identity, but do not re-open every linked root for each text slice.
        if (event["type"] in {"Stop", "UserPromptSubmit", "PublicMessageSegment"}
                and not (name or args or stored_name or stored_args)):
            return []
        roots = file_workspace_roots(self, project, workspace)
        if observe_version:
            self.db.execute("SAVEPOINT work_projection_diagnostics")
            try:
                observe_event(self, project, event, workspace, raw=raw)
            except (OSError, ValueError, TypeError, sqlite3.Error, ContractError):
                self.db.execute("ROLLBACK TO work_projection_diagnostics")
            finally:
                self.db.execute("RELEASE work_projection_diagnostics")
        links = file_links_from_payload(name, args, workspace, observe_version=observe_version, roots=roots)
        if not links and not args and event["type"] == "PostToolUse" and event.get("operation"):
            links = [dict(row) for row in self.db.execute(
                "SELECT relative_path,path_key,checkout_key,relation,version,e.payload AS source_payload FROM work_file_links l "
                "JOIN events e ON e.id=l.event_id AND e.project=l.project WHERE l.project=? AND e.operation=? "
                "AND e.type='PreToolUse' AND e.rowid<(SELECT rowid FROM events WHERE project=? AND id=?) "
                "AND e.conversation=? AND e.agent IS ? AND e.task_id IS ? AND e.task_revision IS ? "
                "AND e.task_write_version IS ? AND e.execution_epoch IS ? AND e.assignment_id IS ? "
                "AND json_extract(e.payload,'$.host_epoch') IS ? "
                "ORDER BY e.rowid DESC LIMIT 16", (project, event["operation"], project, event["id"], event["conversation"],
                event.get("agent"), event.get("task_id"), event.get("task_revision"), event.get("task_write_version"),
                event.get("execution_epoch"), event.get("assignment_id"), payload.get("host_epoch")))]
            links = [link for link in links if link["checkout_key"] in {root["checkout_key"] for root in roots}
                     and _tool(json.loads(link["source_payload"]))[0] == (name or stored_name)]
            for link in links:
                link.pop("source_payload", None)
                link["version"] = (current_file_version(link["relative_path"], workspace,
                                   file_checkout=link["checkout_key"], roots=roots) if observe_version
                                   else {"status": "not_observed", "content_hash": None})
        return links

    def _work_capture_event(self, project, event_id, workspace, *, raw=None, native_context_hint=False,
                            _file_projection=None):
        """调用者已保存事件和当前操作状态；不扩大历史读取范围。"""
        from .runtime import clean, clip, digest
        if not _config(self)["enabled"]:
            return None
        event = self.db.execute(f"SELECT e.* FROM events e WHERE project=? AND id=? AND {available_event_sql('e')}",
                                (project, event_id)).fetchone()
        if not event or event["type"] not in {"PreToolUse", "PostToolUse", "Stop", "UserPromptSubmit", "PublicMessageSegment"}:
            return None
        event = dict(event)
        current_checkout = checkout_key(workspace)
        recorded_checkout = self.db.execute("SELECT checkout_key FROM work_event_checkouts WHERE project=? AND event_id=?",
                                            (project, event_id)).fetchone()
        if recorded_checkout and recorded_checkout[0] != current_checkout:
            from .runtime import ContractError
            raise ContractError("work capture checkout changed")
        self.db.execute("INSERT OR IGNORE INTO work_event_checkouts VALUES(?,?,?)", (project, event_id, current_checkout))
        from .tool_event_input import logical_payload

        payload = json.loads(logical_payload(self.db, project, event_id, event["payload"]))
        raw = _work_payload(raw, payload)
        name, args = _tool(raw)
        stored_name, stored_args = _tool(payload)
        if _learning_tool(name or stored_name):
            return None
        if _file_projection is None and recorded_checkout:
            from .work_recovery import recorded_projection
            _file_projection = recorded_projection(self, project, event, workspace)
        if _file_projection is None:
            links = self._work_file_projection(project, event, workspace, raw=raw)
            file_projection_complete = True
        else:
            from .work_recovery import projection_links
            links = projection_links(event, current_checkout, _file_projection)
            file_projection_complete = _file_projection["complete"]
        for link in links:
            self.db.execute("INSERT OR IGNORE INTO work_file_links VALUES(?,?,?,?,?,?,?)",
                (project, event_id, link["checkout_key"], link["relative_path"], link["path_key"],
                 link["relation"], _json(link["version"])))
        # AG/DSH observe 模式的 Post 可能没有执行归属。新鲜回调可留下一条检索提示，
        # 当前任务只用于下一次查文件历史，不能补写原事件的 task_id 或升级其证据。
        if (native_context_hint and self.host in {"antigravity", "dsh"} and event["type"] == "PostToolUse"
                and event.get("task_id") is None and event.get("agent") is None and links):
            task = self.task(project, event["conversation"])
            trajectory_table = "antigravity_trajectories" if self.host == "antigravity" else "dsh_sessions"
            trajectory = self.db.execute(f"SELECT generation FROM {trajectory_table} WHERE project=? AND conversation=?",
                                         (project, event["conversation"])).fetchone()
            if task and trajectory:
                for link in links:
                    self.db.execute("INSERT OR IGNORE INTO work_file_hints VALUES(?,?,?,?,?,?,?,?)",
                        (project, event_id, link["checkout_key"], link["path_key"], _task_key(task),
                         self.session_epoch(), trajectory["generation"], time.time()))
        if event["type"] == "PreToolUse":
            return None
        kind = ""
        text = ""
        projection_truncated = False
        classification_source = None
        if event["type"] == "PostToolUse":
            if event["outcome"] in {"failed", "conflict"}:
                kind = "tool_failure"
            elif any(link["relation"] == "write_target" for link in links):
                kind = "file_change"
            elif _verification(stored_name or name, stored_args):
                kind = "verification"
            elif (classification_source := self._work_verification_source(project, event, payload, raw, stored_name or name)):
                kind = "verification"
            if not kind:
                return None
            if classification_source and not self.db.execute(
                    f"SELECT 1 FROM events e WHERE project=? AND id=? AND {available_event_sql('e')}",
                    (project, classification_source)).fetchone():
                return None
            response = payload.get("tool_response", payload.get("toolResult", payload.get("error", {})))
            response_text = _json(response)
            projection_truncated = len(response_text) > 700
            text = clip(response_text, 700)
            title = f"{stored_name or name or 'tool'}: {event['outcome']}"
        elif event["type"] == "PublicMessageSegment":
            text = payload.get("text", "")
            kind = payload.get("memory_type", "public_summary")
            title = payload.get("title", "公开工作说明")
        elif event["type"] == "Stop":
            text = payload.get("last_assistant_message", payload.get("message", ""))
            if not isinstance(text, str) or not text.strip():
                return None
            kind, title = "public_summary", "公开工作说明：" + text.strip().splitlines()[0][:85]
        else:
            text = payload.get("prompt", "")
            if not isinstance(text, str) or not text.strip():
                return None
            text = _prompt_text(text)
            if not text.strip():
                return None
            kind = "user_correction" if _correction(text) else "user_request"
            title = ("用户更正：" if kind == "user_correction" else "用户要求：") + text.strip().splitlines()[0][:85]
        if not isinstance(text, str) or not text.strip():
            return None
        public = kind in {"public_summary", "user_correction", "user_request"}
        completion = payload.get("completion", raw.get("completion", "complete"))
        coverage = payload.get("capture_coverage", raw.get("capture_coverage", {}))
        if public and event["type"] != "PublicMessageSegment":
            original = raw.get("last_assistant_message" if event["type"] == "Stop" else "prompt", text)
            if event["type"] == "UserPromptSubmit" and isinstance(original, str):
                original = _prompt_text(original)
            if isinstance(original, str) and len(original) > 1400:
                self._work_capture_public_segments(project, event, workspace, clean(original), kind, title,
                                                   completion, coverage, raw)
        body = {"type": kind, "title": clip(title, 160), "summary": clip(text, 1400),
                "validation_level": "reported" if public else "tool_observed",
                "task_write_version": event.get("task_write_version"),
                "assignment_id": event.get("assignment_id"),
                "coverage": {"projection_only": True, "truncated": bool(payload.get("truncated"))
                             or projection_truncated or len(text) > 1400,
                             "full_original_available": not bool(payload.get("truncated"))}}
        if not file_projection_complete:
            body["coverage"]["file_projection_complete"] = False
        if classification_source:
            body["classification_source_event"] = classification_source
            source = self.db.execute("SELECT business_digest,payload FROM events WHERE project=? AND id=?",
                                     (project, classification_source)).fetchone()
            body["classification_input_digest"] = source["business_digest"] or digest([classification_source, source["payload"]])
        if kind == "verification":
            observed_input = _tool(json.loads(source["payload"]))[1] if classification_source else stored_args
            body["tool_input_preview"] = clip(_json(observed_input), 350)
        if public:
            body.update(completion=completion, execution_authority=False,
                        public_message_id=payload.get("public_message_id", event_id))
            # Internal provenance only. It never becomes a model-visible card
            # field and does not grant source health or completion by itself.
            proof = payload.get("proven_public_response_event")
            if event["type"] == "Stop" and isinstance(proof, str) and re.fullmatch(r"[0-9a-f]{64}", proof):
                body["proven_public_response_event"] = proof
            body["coverage"]["host"] = coverage
            host_truncated = any(value.get("truncated") for value in coverage.values()
                                 if isinstance(value, dict)) if isinstance(coverage, dict) else False
            body["coverage"]["truncated"] |= bool(payload.get("message_truncated") or host_truncated
                or raw.get("last_assistant_message_truncated") or raw.get("prompt_truncated"))
            body["coverage"]["full_original_available"] &= not body["coverage"]["truncated"]
            if event["type"] == "PublicMessageSegment":
                body["coverage"].update(segment=payload["segment"], segments=payload["segments"],
                                         message_chars=payload["message_chars"])
        memory_id = digest([project, "work_event", event_id])[:32]
        source_hash = event.get("capture_digest") or digest(payload)
        present = self.db.execute("SELECT source_hash,body FROM work_memories WHERE project=? AND id=?",
                                  (project, memory_id)).fetchone()
        if present:
            existing_links = [dict(row) for row in self.db.execute(
                "SELECT relative_path FROM work_file_links WHERE project=? AND event_id=?", (project, event_id))]
            self._work_index(project, memory_id, json.loads(present["body"]), existing_links)
            return {"memory_id": memory_id, "indexed": False, "reindexed": True}
        self.db.execute("INSERT INTO work_memories VALUES(?,?,?,1,?,?,?,?,?,?,?,?)",
            (project, memory_id, event_id, _json(body), source_hash, current_checkout,
             event["conversation"], event.get("task_id"), event.get("task_revision"), event.get("agent"), event["created"]))
        self.db.execute("INSERT INTO work_memory_sources VALUES(?,?,?,?,?)", (project, memory_id, event_id,
                         source_hash, self.work_source_snapshot(project, event_id)["source_version"]))
        self._work_index(project, memory_id, body, links, clear_existing=False)
        return {"memory_id": memory_id, "indexed": True}

    def _work_capture_public_segments(self, project, event, workspace, text, kind, title, completion, coverage, raw):
        """Preserve bounded public message windows as evidence, without reading transcripts."""
        from .runtime import digest
        if not self.db.execute(f"SELECT 1 FROM events e WHERE project=? AND id=? AND {available_event_sql('e')}",
                               (project, event["id"])).fetchone():
            return
        maximum, size = 65536, 1200
        visible = text[:maximum]
        total = (len(visible) + size - 1) // size
        visible_digest = digest(visible)
        # Match the original window before segmentation loses credential labels.
        # Preserve the old offsets and fingerprints for provenance and replay.
        spans = context_handle_value_spans(text)
        span = next(spans, None)
        for index, start in enumerate(range(0, len(visible), size)):
            end = min(start + size, len(visible))
            payload = {"text": visible[start:end], "memory_type": kind,
                       "title": title[:100] + f" [{index + 1}/{total}]", "public_message_id": event["id"],
                       "segment": index, "segments": total, "completion": completion,
                       "capture_coverage": coverage, "message_chars": len(text),
                       "message_truncated": (len(text) > maximum or raw.get("last_assistant_message_truncated") is True
                                             or raw.get("prompt_truncated") is True),
                       "execution_authority": False}
            parts = []
            position = start
            while span is not None and span[0] < end:
                left, right = span
                if left >= start:
                    parts.extend((visible[position:left], "[REDACTED]"))
                position = min(right, end)
                if right > end:
                    break
                span = next(spans, None)
            projected_text = "".join(parts) + visible[position:end] if position > start else None
            segment, fresh = self._event(project, event["conversation"], "PublicMessageSegment", payload,
                event_id=["public-message", event["id"], visible_digest, index], outcome="reported",
                task_id=event.get("task_id"), task_revision=event.get("task_revision"),
                task_write_version=event.get("task_write_version"), execution_epoch=event.get("execution_epoch"),
                agent_id=event.get("agent"), assignment_id=event.get("assignment_id"),
                _public_segment_text=projected_text)
            if fresh:
                # A delayed rebuild is not a new user statement or delivery.
                # Keep the original observation time for ranking and stage windows.
                self.db.execute("UPDATE events SET created=? WHERE project=? AND id=?",
                                (event["created"], project, segment["id"]))
            self._work_capture_event(project, segment["id"], workspace)

    def _work_index(self, project, memory_id, body, links, *, clear_existing=True):
        from .knowledge_index import terms
        from .runtime import clean
        # Both IDs are UNINDEXED in FTS5. Only a replacement needs a scan.
        # The new-record paths just inserted the unique authoritative row in
        # this transaction. Recovery of existing records still replaces terms.
        if clear_existing:
            self.db.execute("DELETE FROM work_memory_fts WHERE project=? AND id=?", (project, memory_id))
        if self.db.execute(f"SELECT 1 FROM work_memories m WHERE m.project=? AND m.id=? AND {_available_memory_sql('m')}",
                           (project, memory_id)).fetchone():
            body = clean(body)
            text = " ".join(terms(" ".join([body.get("title", ""), body.get("summary", ""),
                                            *(item.get("relative_path", "") for item in links)])))
            self.db.execute("INSERT INTO work_memory_fts VALUES(?,?,?)", (project, memory_id, text))
        self.db.execute("DELETE FROM work_index_pending WHERE project=? AND memory_id=?", (project, memory_id))

    def _work_repair_index(self, project, *, limit=16):
        """Refresh derived lexical terms, without recapturing or changing source facts."""
        if not _config(self)["enabled"]:
            return 0
        if not self.db.in_transaction:
            with self.transaction():
                return self._work_repair_index(project, limit=limit)
        rows = self.db.execute("SELECT p.memory_id,m.body,m.event_id FROM work_index_pending p "
            "LEFT JOIN work_memories m ON m.project=p.project AND m.id=p.memory_id "
            "WHERE p.project=? ORDER BY p.memory_id LIMIT ?", (project, limit)).fetchall()
        if rows:
            # Clear this bounded page in one pass inside the repair savepoint.
            self.db.execute("DELETE FROM work_memory_fts WHERE project=? AND id IN (SELECT value FROM json_each(?))",
                            (project, _json([row["memory_id"] for row in rows])))
        for row in rows:
            if row["body"] is None:
                self.db.execute("DELETE FROM work_index_pending WHERE project=? AND memory_id=?", (project, row["memory_id"]))
                continue
            links = self.db.execute("SELECT f.relative_path FROM work_memory_sources s JOIN work_file_links f "
                "ON f.project=s.project AND f.event_id=s.event_id WHERE s.project=? AND s.memory_id=?",
                (project, row["memory_id"])).fetchall()
            self._work_index(project, row["memory_id"], json.loads(row["body"]), [dict(link) for link in links],
                             clear_existing=False)
        return len(rows)

    def work_source_snapshot(self, project, event_id):
        from .runtime import digest
        event = self.db.execute(f"SELECT e.*, {available_event_sql('e')} AS source_available "
                                "FROM events e WHERE project=? AND id=?", (project, event_id)).fetchone()
        if event is None:
            return {"event_id": event_id, "state": "missing", "source_version": digest([event_id, "missing"])}
        event = dict(event)
        if not event["source_available"]:
            return {"event_id": event_id, "state": "invalidated",
                    "capture_digest": event.get("capture_digest") or digest(json.loads(event["payload"])),
                    "source_version": digest([event_id, event["payload"], "invalidated"])}
        operation = self.db.execute("SELECT * FROM operations WHERE project=? AND id=?",
            (project, event.get("operation"))).fetchone() if event.get("operation") else None
        current = dict(operation) if operation else {}
        if current.get("conflict") or current.get("state") == "conflict" or event["outcome"] == "conflict":
            state = "conflicted"
        elif current.get("decision") == "denied" or event["outcome"] == "denied":
            state = "denied"
        elif event["type"] in {"Stop", "UserPromptSubmit", "PublicMessageSegment"}:
            state = "reported"
        else:
            state = current.get("observation", event["outcome"])
        signature = {key: current.get(key) for key in ("decision", "observation", "conflict", "state", "last_event")}
        return {"event_id": event_id, "capture_digest": event.get("capture_digest") or digest(json.loads(event["payload"])),
                "state": state, "source_version": digest([event["id"], event["payload"], signature])}

    def _work_source_item(self, project, row, *, preview_query=None, _source_cache=None):
        from .runtime import clean, digest
        row = dict(row)
        original_body = json.loads(row["body"])
        body = clean(original_body)
        sources = self.db.execute("SELECT event_id,source_hash,source_version FROM work_memory_sources WHERE project=? AND memory_id=? ORDER BY event_id",
                                  (project, row["id"])).fetchall()
        cache = {} if _source_cache is None else _source_cache
        snapshot_cache = cache.setdefault("snapshots", {})
        snapshots = []
        for source in sources:
            if source["event_id"] not in snapshot_cache:
                snapshot_cache[source["event_id"]] = self.work_source_snapshot(project, source["event_id"])
            snapshots.append(snapshot_cache[source["event_id"]])
        dependencies = list(snapshots)
        for reference in (row["event_id"], body.get("classification_source_event")):
            if isinstance(reference, str):
                if reference not in snapshot_cache:
                    snapshot_cache[reference] = self.work_source_snapshot(project, reference)
                dependencies.append(snapshot_cache[reference])
        if any(snapshot["state"] == "invalidated" for snapshot in dependencies):
            return ({"memory_id": row["id"], "revision": row["revision"], "state": "invalidated",
                     "source_version": digest([row["id"], row["revision"], dependencies]),
                     "source_changed": True, "automatic_eligible": False, "type": body["type"],
                     "title": "工作记录来源已失效", "summary": "", "files_count": 0}, [], "source_invalidated")
        mismatch = any(snapshot.get("capture_digest") != source["source_hash"] for source, snapshot in zip(sources, snapshots))
        changed = any(snapshot["source_version"] != source["source_version"] for source, snapshot in zip(sources, snapshots))
        dependency_states = {s["state"] for s in dependencies}
        state = ("missing" if not sources or "missing" in dependency_states else
                 "conflicted" if "conflicted" in dependency_states else
                 "denied" if "denied" in dependency_states else
                 "source_changed" if mismatch else
                 "source_changed" if row["event_id"] is None and changed else
                 snapshots[0]["state"] if row["event_id"] is not None and len(snapshots) == 1 else "model_reported")
        files = []
        link_cache = cache.setdefault("file_links", {})
        for source in sources:
            if source["event_id"] not in link_cache:
                link_cache[source["event_id"]] = [dict(file) for file in self.db.execute(
                    "SELECT * FROM work_file_links WHERE project=? AND event_id=? ORDER BY checkout_key,path_key,relation LIMIT 16",
                    (project, source["event_id"]))]
            for file in link_cache[source["event_id"]]:
                item = {"relative_path": file["relative_path"], "checkout_key": file["checkout_key"],
                        "relation": file["relation"], "version": json.loads(file["version"])}
                if item not in files:
                    files.append(item)
        from .candidate_references import lineage_risk
        lineage_cache = cache.setdefault("lineage", {})
        reference_risks = []
        for source in sources:
            if source["event_id"] not in lineage_cache:
                lineage_cache[source["event_id"]] = lineage_risk(self, project, source["event_id"])
            risk = lineage_cache[source["event_id"]]
            if risk and risk.get("blocked", True):
                reference_risks.append(risk)
        from .work_publication_risk import assess
        publication_cache = cache.setdefault("publication", {})
        material_key = (original_body.get("summary", ""), tuple(source["event_id"] for source in sources))
        if material_key not in publication_cache:
            publication_cache[material_key] = assess(self, project, material_key[0], list(material_key[1]))
        publication_risks = publication_cache[material_key]
        source_identity = [row["revision"], row["body"], snapshots, reference_risks]
        if publication_risks:
            source_identity.append({"published_knowledge_risk": publication_risks})
        if body != original_body:
            # Refresh affected display receipts, not the authority hash or
            # evidence grade. Unaffected historical identities stay stable.
            source_identity.append({"masked_projection": digest(body)})
        # Capture mismatch can change health without changing the live snapshot.
        # Keep healthy legacy fingerprints stable; only append the missing risk.
        if mismatch:
            source_identity.append({"capture_state": state})
        if state in {"missing", "conflicted", "denied"} and not any(s["state"] == state for s in snapshots):
            source_identity.append({"dependency_state": state})
        risk_kind = ("source_missing" if state == "missing" else
                     "capture_mismatch" if mismatch else
                     "operation_conflict" if state == "conflicted" else
                     "operation_denied" if state == "denied" else
                     "source_failed" if any(snapshot["state"] == "failed" for snapshot in snapshots) else
                     "summary_source_changed" if state == "source_changed" else
                     "candidate_reference_risk" if reference_risks else
                     "published_knowledge_risk" if publication_risks else None)
        return ({"memory_id": row["id"], "revision": row["revision"],
                "source_version": digest(source_identity), "state": state,
                **({"automatic_eligible": False} if state in {"missing", "conflicted", "denied", "source_changed"} else {}),
                **({"automatic_eligible": False, "file_projection_incomplete": True}
                   if body.get("coverage", {}).get("file_projection_complete") is False else {}),
                **({"candidate_reference_risk": reference_risks, "automatic_eligible": False} if reference_risks else {}),
                **({"published_knowledge_risk": publication_risks, "automatic_eligible": False} if publication_risks else {}),
                "type": body["type"], "title": _work_display_title(body, files),
                "summary": (_work_preview(body["summary"], preview_query) if preview_query is not None else body["summary"][:240]),
                "completion": body.get("completion", "complete"), "execution_authority": False,
                "validation_level": body["validation_level"], "source_event_refs": [source["event_id"] for source in sources],
                "files_count": len(files), "coverage": body.get("coverage", {}),
                "created": row["created"], "summary_only": True, "read_required": True,
                "permission_restored": False, "source_changed": changed,
                "task_binding_known": row["task_id"] is not None,
                }, files, risk_kind)

    def _work_item(self, project, row, *, workspace=None, file_paths=None, preview_query=None,
                   _previous_file_state=None, _file_versions=None, _file_roots=None,
                   _source_projection=None, _include_source_risk=False, _preview_mode=None, _notice_gate=None):
        from .runtime import digest
        source_item, source_files, risk_kind = (_source_projection if _source_projection is not None else
            self._work_source_item(project, row, preview_query=preview_query))
        files = [dict(file) for file in source_files]
        focus = {str(path) for path in (file_paths or [])[:3]}
        if focus:
            files.sort(key=lambda item: (item["relative_path"] not in focus and _file_focus_key(item) not in focus,
                                         item["checkout_key"], item["relative_path"], item["relation"]))
        # Recall and delivery must spend the preview budget on the same file
        # identities. Several historical edits of one file are still separate
        # evidence in the source and in explicit reads.
        history = {}
        if _preview_mode or _previous_file_state:
            for file in files:
                key = _file_focus_key(file)
                if _preview_mode == "transition" and focus and key not in focus:
                    continue
                history.setdefault(key, []).append(file)
            files = [group[0] for group in history.values()]
        roots = (_file_roots if _file_roots is not None else file_workspace_roots(self, project, workspace)) if workspace else []
        primary_key = next((root["checkout_key"] for root in roots if root.get("primary")), None)
        versions = {} if _file_versions is None else _file_versions
        def state_key(item):
            return item["relative_path"] if item["checkout_key"] == primary_key else _file_focus_key(item)
        observed = {}
        def observe(item):
            from .work_files import compare_file_versions
            identity = (item["checkout_key"], item["relative_path"])
            if identity not in versions:
                versions[identity] = current_file_version(item["relative_path"], workspace,
                    file_checkout=item["checkout_key"], roots=roots)
            item["current_version"] = versions[identity]
            comparisons = [compare_file_versions(link["version"], item["current_version"])
                           for link in history.get(_file_focus_key(item), [item])]
            item["version_changed"] = any(check["changed"] for check in comparisons)
            # A transition compares the current stat with the displayed
            # baseline. An older unavailable revision must not mask a verified
            # restoration. General history indices still flag incomplete history.
            uncertain = all if _previous_file_state or _preview_mode == "transition" else any
            if uncertain(check["unverified"] for check in comparisons):
                item["version_unverified"] = True
            observed[state_key(item)] = digest(item["current_version"])
        file_observation = None
        if isinstance(_previous_file_state, dict) and _previous_file_state and workspace:
            previous = {key: value for key, value in _previous_file_state.items()
                        if isinstance(key, str) and isinstance(value, str)}
            selected_keys = set(list(previous)[:WORK_EXPOSURE_FILE_CHECK_LIMIT])
            candidates, seen = [], set()
            for item in files:
                key = state_key(item)
                if key in selected_keys and key not in seen:
                    candidates.append(item)
                    seen.add(key)
                    observe(item)
            changed_keys = {key for key, value in observed.items() if previous[key] != value}
            # Another memory may already have shown the leading versions.
            # Rank them after new transitions without advancing this receipt.
            covered = set()
            if _notice_gate is not None and len(changed_keys) > 3:
                covered = _notice_gate.covered_paths({state_key(item): observed[state_key(item)]
                    for item in candidates if state_key(item) in changed_keys and item.get("version_changed")
                    and not item.get("version_unverified")})
            # Verification covers bounded previously shown identities. The
            # three-file card is chosen afterwards, so an unchanged companion
            # cannot hide a later displayed file's actual transition.
            candidates.sort(key=lambda item: (state_key(item) not in changed_keys,
                                              state_key(item) in covered, state_key(item), item["relation"]))
            visible_files = candidates[:3]
            focus = {_file_focus_key(item) for item in visible_files}
            unverified = any(item.get("version_unverified") for item in candidates)
            file_observation = {"complete": len(observed) == len(previous) and not unverified,
                "checked_count": len(observed), "total_count": len(previous),
                "limit": WORK_EXPOSURE_FILE_CHECK_LIMIT}
            if _notice_gate is not None and len(observed) > len(visible_files):
                # Changes outside the preview invalidate a pathless reminder.
                # The observation never advances a file's delivery baseline.
                file_observation["_observed_version"] = digest(observed)
            if len(previous) > WORK_EXPOSURE_FILE_CHECK_LIMIT:
                file_observation["reason"] = "file_check_limit"
            elif len(observed) != len(previous):
                file_observation["reason"] = "file_association_unavailable"
            elif unverified:
                file_observation["reason"] = "file_state_unverified"
        else:
            visible_files = files[:3]
            if workspace:
                for item in visible_files:
                    observe(item)
        states = {state_key(item): observed[state_key(item)] for item in visible_files if state_key(item) in observed}
        file_state = states or None
        result = dict(source_item, files=visible_files, file_state=file_state, file_focus=sorted(focus))
        # The source identity is cached, but a filename-focused index keeps
        # the same title ordering as its visible file relationship preview.
        if _work_source_recheck(result):
            result.update(title="工作历史来源需复核", summary="", reference_status="source_recheck",
                          automatic_eligible=False)
        else:
            result["title"] = _work_display_title(_body_projection(row), files)
        if file_observation is not None:
            result["file_observation"] = file_observation
        if any(item.get("version_unverified") for item in visible_files):
            result["source_files_unverified"] = True
        if _include_source_risk and risk_kind:
            result["_source_risk_kind"] = risk_kind
        return result

    def _work_search_rows(self, project, query, *, file_path=None, workspace=None, limit=5,
                          conversation=None, agent_id=None, task_state=None, exclude_event_id=None,
                          automatic=False, handoff=False, _row_gate=None, _reader=None):
        from .knowledge_index import normalized_query_plan, _MAX_QUERY_CHARS
        from .runtime import ContractError
        query_limit = _MAX_QUERY_CHARS if automatic else 8000
        if not isinstance(query, str) or len(query) > query_limit:
            raise ContractError(f"work query must be text of at most {query_limit} characters")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ContractError("work search limit must be 1..20")
        clauses, params = ["m.project=?", _available_memory_sql("m")], [project]
        if handoff:
            if not conversation or not workspace or not isinstance(task_state, dict) or not task_state.get("id"):
                return []
            if agent_id and not task_state.get("assignment_id"):
                return []
            clauses.extend(["m.workspace_key=?", "json_extract(m.body,'$.type') IN ('public_summary','work_summary')",
                            "COALESCE(json_extract(m.body,'$.completion'),'complete')='complete'",
                            "COALESCE(json_extract(m.body,'$.coverage.segments'),1)=1",
                            "COALESCE(json_extract(m.body,'$.coverage.truncated'),0)=0",
                            "json_extract(m.body,'$.assignment_id') IS ?"])
            params.extend((checkout_key(workspace), task_state.get("assignment_id")))
        if exclude_event_id is not None:
            # Public-message segments retain the original event identity.
            # Exclude before LIMIT so the current prompt cannot crowd out history.
            clauses.append("m.event_id IS NOT ? AND COALESCE(json_extract(m.body,'$.public_message_id'),'')!=?")
            params.extend((exclude_event_id, exclude_event_id))
        joins = ""
        plan = normalized_query_plan(query)
        specific = plan["named_query"]["specific"] if automatic else ()
        if file_path is not None:
            if workspace is None:
                raise ContractError("file search requires a workspace")
            target = normalize_file_target(file_path, workspace, observe_version=False,
                                           roots=file_workspace_roots(self, project, workspace))
            if target is None:
                raise ContractError("file search target must be inside workspace")
            clauses.append("EXISTS(SELECT 1 FROM work_memory_sources s JOIN work_file_links l ON l.project=s.project AND l.event_id=s.event_id WHERE s.project=m.project AND s.memory_id=m.id AND l.checkout_key=? AND l.path_key=?)")
            params.extend((target["checkout_key"], target["path_key"]))
        elif query.strip():
            selected = plan["recall_terms"]
            if not selected:
                return []
            joins = " JOIN work_memory_fts f ON f.project=m.project AND f.id=m.id "
            clauses.append("work_memory_fts MATCH ?")
            expression = " OR ".join('"' + word.replace('"', '""') + '"' for word in selected)
            if specific:
                # These identifiers are mandatory at the final relevance
                # gate. Recent generic matches must not crowd them out.
                required = " AND ".join('"' + word.replace('"', '""') + '"' for word in specific)
                expression = f"({expression}) AND {required}"
            params.append(expression)
        if conversation is not None:
            clauses.append("m.conversation=? AND m.agent IS ?")
            params.extend((conversation, agent_id))
            if isinstance(task_state, dict) and task_state.get("id"):
                clauses.append("m.task_id=? AND m.task_revision=?")
                params.extend((task_state["id"], task_state.get("revision")))
            if isinstance(task_state, dict) and task_state.get("assignment_id"):
                clauses.append("json_extract(m.body,'$.assignment_id')=?")
                params.append(task_state["assignment_id"])
        columns, rank = "m.*", ""
        if automatic and _reader is not None:
            # Rank before the bounded pool is cut. Short old answers and
            # regenerated summaries must not crowd out current evidence.
            cutoff = time.time() - BACKGROUND_SUMMARY_AGE
            columns += "," + _BACKGROUND_SQL
            params = [cutoff, *_reader.binding, cutoff, cutoff, *params]
            if joins or file_path is not None:
                rank = "history_only,"
        ordering = " ORDER BY " + rank + ("bm25(work_memory_fts)," if joins else "") + "m.created DESC,m.id DESC"
        select = "SELECT " + columns + " FROM work_memories m" + joins + " WHERE " + " AND ".join(clauses)
        pool_limit = min(100 if automatic else 200, limit * 10)
        rows = self.db.execute(select + ordering + " LIMIT ?", (*params, pool_limit)).fetchall()
        history_topic = _request_history_topic(query) if automatic and not handoff else None
        if history_topic is not None:
            topic_plan = normalized_query_plan(history_topic)
            # Removing natural-language framing must not erase an error code,
            # version or path containing words such as "original"/"问题".
            if (plan["automatic_safe"] and set(plan["exact_anchors"]).issubset(topic_plan["exact_anchors"])):
                plan = topic_plan
        receipt_query = _write_receipt_query(plan)
        if (not handoff and not receipt_query and len(rows) == pool_limit
                and any(_metadata_only_write(json.loads(row["body"])) or automatic and history_topic is None
                        and json.loads(row["body"]).get("type") == "user_request" for row in rows)):
            # A bounded second lane prevents bursts of requests/receipts from
            # hiding older evidence. Scope and the final match gates stay equal.
            excluded = "('file_change','user_request')" if automatic and history_topic is None else "('file_change')"
            other = self.db.execute(select + " AND json_extract(m.body,'$.type') NOT IN " + excluded + ordering
                                    + " LIMIT ?", (*params, pool_limit)).fetchall()
            found = {row["id"] for row in rows}
            rows.extend(row for row in other if row["id"] not in found)
        if automatic and _reader is not None and file_path is None and not specific:
            # A general topic cannot use an old answer, even as a pointer.
            # Drop it before parsing, scoring or checking any file links.
            rows = [row for row in rows if not row["history_only"]]
        if (query.strip() or automatic or file_path is not None) and not handoff:
            selected = plan["terms"][:64]
            from .knowledge_index import match_terms
            # Identical public text can occur in many conversations. Reuse
            # only lexical counts within this bounded query, never eligibility,
            # task identity, source validation or delivery receipts.
            lexical = {}

            def score(row):
                body = json.loads(row["body"])
                key = (body["title"], body["summary"])
                if key not in lexical:
                    values = set(match_terms(body["title"] + " " + body["summary"]))
                    lexical[key] = (sum(term in values for term in selected),
                                    all(anchor in values for anchor in plan["exact_anchors"]))
                matches, exact = lexical[key]
                # A file acknowledgement is still an audit record, but a
                # matching public explanation is a more useful answer. Exact
                # technical identities and explicit receipt requests retain
                # normal lexical ordering; no source or authority is changed.
                receipt = _metadata_only_write(body)
                content_role = receipt if receipt_query else not receipt
                useful = _work_priority(body) if automatic else 0
                if automatic and history_topic is not None:
                    useful = 5 if body.get("type") in {"user_request", "user_correction"} else useful
                # On recovery prefer the current task among topic matches.
                # Explicit history, corrections and constraints retain precedence.
                local = bool(_reader and _reader.compact and history_topic is None and _reader.owns(row, body))
                return (exact, bool(matches), content_role, useful >= 4, local, useful, matches, _work_priority(body),
                        row["created"], row["id"])
            rows = sorted(rows, key=score, reverse=True)
        selected_rows, counts, requests, history = [], {}, [], []
        deliveries, title_only = {}, []
        heads = None
        query_gate = automatic and query.strip() and file_path is None
        direct_terms = ({word for word in plan["terms"] if len(word) > 1}
                        if query_gate and _reader and not _reader.compact and history_topic is None and not handoff
                        else set())
        request_anchors = set(plan["exact_anchors"]) if query_gate and history_topic is None else set()
        if query_gate:
            from .knowledge_index import _match_info
            from .solution_scope import scope_conflict, work_declaration
            if not plan["automatic_safe"]:
                return []
            intent = plan["automatic_intent"]
            # Explicit history lookups ask for the old wording itself.
            if history_topic is not None and "data_purpose" in intent:
                intent = {key: value for key, value in intent.items() if key != "data_purpose"}
            weights = {word: 2 if re.fullmatch(r"[\u3400-\u9fff]+", word) and len(word) > 1 else 1
                       for word in plan["terms"]}
            denominator = sum(weights.values())
        reports, alternative, verified_delivery = {}, None, None
        if (query_gate and _reader and (_reader.recovery_stage or _reader.protect_preview)
                and history_topic is None and not handoff):
            from .compact_progress import stage_reports
            reports = stage_reports(rows, _reader, query)
        for row in rows:
            # Once full, consider at most one additional hit from this pool.
            # It must pass the same lexical, scope and source gates.
            if len(selected_rows) >= limit and row["event_id"] != alternative:
                continue
            body = _body_projection(row)
            if automatic and _metadata_only_write(body):
                continue
            if automatic and _work_prompt_metadata(body):
                continue  # Legacy envelope-only projections remain accessible through explicit history reads.
            if automatic and body.get("type") == "user_request" and history_topic is None:
                text = body.get("summary", "")
                if not _request_has_context(text):
                    continue
                if (_reader and not _reader.owns(row, body) and _TEMPORARY_ASSIGNMENT.search(text)
                        and not _STANDING_INSTRUCTION.search(text)):
                    continue
            if query_gate:
                declared = None if handoff else work_declaration(body)
                if declared and scope_conflict(declared, plan["named_query"]):
                    continue  # An inapplicable summary must not take the last recall slot.
                if (request_anchors and body.get("type") == "user_request"
                        and _request_excludes_anchor(body.get("summary", ""), request_anchors)):
                    continue
                if (plan["automatic_intent"]["action_only"] and body.get("type") == "user_request"
                        and not _constraint_request(body["summary"])):
                    continue
                # A user's correction may quote the very status it rejects.
                # Preserve that role without bypassing the original match gate.
                row_intent = {} if body.get("type") == "user_correction" else intent
                comparable = _json({"title": body["title"], "content": body["summary"], "knowledge_kind": "",
                                    "validation_level": body.get("validation_level")})
                if not denominator or not _match_info(comparable, weights, denominator,
                                                       plan["meaningful"], _anchors=plan["exact_anchors"],
                                                       _intent=row_intent, _focus=plan["focused_settings"])["auto_eligible"]:
                    continue
                # Prefer recorded results over a previous short question about
                # the same subject. Keep explicit user constraints/corrections;
                # source-reported user facts remain a fallback when no result exists.
                if body.get("type") == "user_request" and history_topic is None and not _constraint_request(body["summary"]):
                    requests.append(row)
                    continue
            if automatic and _reader is not None and row["history_only"]:
                history.append(row)
                continue
            report = reports.get(row["id"])
            if report and report.guarded:
                row = dict(row, guarded_stage=report.stage)
            elif query_gate and _reader and _reader.recovery_stage and history_topic is None and not handoff:
                stage = _reader.snapshot_stage(row, body)
                if stage and body.get("coverage", {}).get("truncated"):
                    # Only a matching, complete local segment from this same
                    # bounded result pool can explain a clipped status report.
                    if heads is None:
                        heads = _complete_heads(rows)
                    head = heads.get(row["event_id"])
                    if (not head or _reader.snapshot_stage(*head) != stage
                            or not _same_delivery_preview((row, body), head, query)):
                        stage = None
                if stage:
                    # Decide before applying the slot limit. A stale report
                    # should not crowd out an eligible result or pending handoff.
                    history.append(dict(row, history_only=1, history_stage=stage))
                    continue
            parent = body.get("public_message_id", row["id"])
            if counts.get(parent, 0) >= 2:
                continue
            if direct_terms and _title_only_continuation(body, direct_terms):
                title_only.append((parent, row))
                continue
            if _row_gate is not None and not _row_gate(row):
                continue
            if automatic and _reader is not None and file_path is None and body.get("type") == "public_summary":
                candidate = (row, body)
                if parent in deliveries and _same_delivery_preview(deliveries[parent], candidate, query):
                    continue
                deliveries[parent] = candidate
            counts[parent] = counts.get(parent, 0) + 1
            if report:
                preferred = report.alternative(body, query, plan, _reader.recovery_stage)
                if preferred and verified_delivery is None:
                    # A later retraction need not repeat any search terms. Verify
                    # the last public Stop once, independently of the FTS pool.
                    latest = self._previous_stage_row(project, _reader, transition=None)
                    verified_delivery = latest["event_id"] if latest else False
                if preferred and preferred == verified_delivery:
                    row = dict(row, history_stage=report.stage, replaced_by=preferred)
                    alternative = preferred
            selected_rows.append(row)
            if len(selected_rows) >= limit and (not alternative or alternative in deliveries):
                break
        if alternative and alternative in deliveries:
            from .compact_progress import prefer_delivery
            selected_rows = prefer_delivery(selected_rows, deliveries[alternative])[:limit]
        # Keep one fallback per uncovered source, behind direct matches. The
        # same source cannot take a second slot just by inheriting its title.
        for parent, row in title_only:
            if len(selected_rows) == limit:
                break
            if parent not in counts and (_row_gate is None or _row_gate(row)):
                selected_rows.append(row)
                counts[parent] = 1
        if automatic and not selected_rows:
            for row in requests:
                body = json.loads(row["body"])
                parent = body.get("public_message_id", row["id"])
                if _row_gate is not None and not _row_gate(row):
                    continue
                if counts.get(parent, 0) >= 2:
                    continue
                counts[parent] = counts.get(parent, 0) + 1
                selected_rows.append(row)
                if len(selected_rows) == limit:
                    break
        # One exact lookup hint only when no current evidence survived. Do
        # not spend the normal recall slots on old model decisions.
        if not selected_rows:
            for row in history:
                if _row_gate is None or _row_gate(row):
                    return [row]
        return selected_rows

    def work_search(self, project, query="", *, file_path=None, workspace=None, limit=5, max_chars=3000):
        _budget(max_chars)
        with _snapshot(self):
            output = {"status": "ok", "items": [], "summary_only": True, "knowledge_status": "working_history",
                      "truncated": False, "omitted_count": 0, "index_version": WORK_INDEX_VERSION}
            if not _config(self)["enabled"]:
                return dict(output, status="disabled")
            rows = self._work_search_rows(project, query, file_path=file_path, workspace=workspace, limit=limit)
            for row in rows:
                target = normalize_file_target(file_path, workspace, observe_version=False,
                    roots=file_workspace_roots(self, project, workspace)) if file_path and workspace else None
                card = self._work_item(project, row, workspace=workspace,
                                       file_paths=[_file_focus_key(target)] if target else None)
                if not _work_source_recheck(card) and _work_file_risk(card):
                    card.update(title="历史文件资料，需复核", summary="", reference_status="file_recheck")
                elif _work_prompt_metadata(card):
                    card.update(title="历史对话引用", summary="", reference_status="prompt_metadata")
                # 默认检索只给索引；精确 stat、长摘要与完整来源在 read 中展开。
                card["files"] = [{**{key: item[key] for key in ("relative_path", "checkout_key", "relation", "version_changed", "version_unverified") if key in item},
                                  **({"current_version_status": item.get("current_version", {}).get("status", "unknown")}
                                     if item.get("version_unverified") else {})}
                                 for item in card["files"]]
                card["summary"] = card["summary"][:120]
                card["title"] = card["title"][:100]
                card["source_event_refs"] = card["source_event_refs"][:3]
                card.pop("file_focus", None)
                candidate = dict(output, items=output["items"] + [card])
                if len(_json(candidate)) > max_chars:
                    card["summary"] = card["summary"][:60]
                    card["title"] = card["title"][:70]
                    card.pop("coverage", None)
                    candidate = dict(output, items=output["items"] + [card])
                if len(_json(candidate)) <= max_chars:
                    output["items"].append(card)
                else:
                    output["omitted_count"] += 1
            output["truncated"] = bool(output["omitted_count"])
            return output

    def work_read(self, project, memory_id, *, expected_revision=None, offset=0, max_chars=6000, section="summary", workspace=None,
                  _delivery=None, _delivery_scope=None, _reread=False):
        from .runtime import ContractError
        _budget(max_chars, 1024, 50000)
        if section not in {"summary", "evidence"}:
            raise ContractError("work section must be summary or evidence")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ContractError("offset must be a nonnegative integer")
        if expected_revision is not None and (isinstance(expected_revision, bool)
                or not isinstance(expected_revision, int) or expected_revision < 1):
            raise ContractError("expected_revision must be a positive integer")
        with _snapshot(self):
            if not _config(self)["enabled"]:
                return {"status": "disabled", "items": []}
            row = self.db.execute("SELECT * FROM work_memories WHERE project=? AND id=?", (project, memory_id)).fetchone()
            if row is None:
                raise ContractError("unknown work memory")
            if expected_revision is not None and expected_revision != row["revision"]:
                raise ContractError("work revision changed; search again")
            result = self._work_item(project, row, workspace=workspace)
            if result["state"] == "invalidated":
                raise ContractError("work source invalidated; search again")
            if not _work_source_recheck(result) and _work_file_risk(result):
                result["reference_status"] = "file_recheck"
            elif _work_prompt_metadata(result):
                result["reference_status"] = "prompt_metadata"
            result["file_check"] = _read_file_check(self, project, memory_id, workspace)
            if result["files_count"] > len(result["files"]):
                result["files_omitted"] = result["files_count"] - len(result["files"])
            if _delivery is not None and not _reread:
                receipt = _delivery.completed(result, _delivery_scope, section=section, offset=offset, max_chars=max_chars)
                if receipt is not None:
                    return receipt
            body = _body_projection(row)
            if section == "summary":
                text = body["summary"]
            else:
                text = self._work_evidence_text(project, result["source_event_refs"])
            if offset > len(text):
                raise ContractError("offset exceeds work section length")
            result.pop("summary", None)
            result.update(status="ok", section=section, section_length=len(text), offset=offset,
                          content="", next_offset=None, truncated=False)
            # Preserve a complete first-page response when its full details fit.
            # Bound the trial by the response budget, even for very long evidence.
            if offset == 0 and len(text) <= max_chars:
                result["content"] = text
                if len(_json(result)) <= max_chars:
                    return result
                result["content"] = ""
            # Previews may shrink; full source and bounded file checks remain.
            _read_metadata_preview(result, max_chars, paginated=True)
            if len(text) - offset <= max_chars:
                result.update(content=text[offset:], next_offset=None, truncated=False)
                # At large offsets, replacing next_offset's integer with null
                # can make the final page shorter than a preceding prefix.
                if len(_json(result)) <= max_chars:
                    return result
            low, high = 0, min(len(text) - offset, max_chars)
            while low < high:
                middle = (low + high + 1) // 2
                end = offset + middle
                result.update(content=text[offset:end], next_offset=end if end < len(text) else None,
                              truncated=end < len(text))
                if len(_json(result)) <= max_chars:
                    low = middle
                else:
                    high = middle - 1
            result.update(content=text[offset:offset + low], next_offset=offset + low if offset + low < len(text) else None,
                          truncated=offset + low < len(text))
            while len(_json(result)) > max_chars and result["content"]:
                low -= 1
                result.update(content=text[offset:offset + low], next_offset=offset + low, truncated=True)
            if len(_json(result)) > max_chars or (not low and offset < len(text)):
                raise ContractError("budget cannot fit work identity and page")
            return result

    def _work_evidence_text(self, project, refs):
        from .runtime import clean
        from .tool_event_input import logical_payload

        evidence = []
        for ref in refs:
            event = self.db.execute(f"SELECT id,type,outcome,payload,capture_digest FROM events e WHERE project=? AND id=? "
                                    f"AND {available_event_sql('e')}",
                                    (project, ref)).fetchone()
            item = dict(event) if event else {"id": ref, "state": "missing"}
            if event:
                try:
                    payload = logical_payload(self.db, project, ref, item["payload"])
                    item["payload"] = _json(clean(json.loads(payload)))
                except json.JSONDecodeError:
                    item["payload"] = clean(item["payload"])
            evidence.append(item)
        return _json({"projection_only": True, "events": evidence})

    def work_record_exposure(self, project, conversation, items, agent_id=None, *, delivery="persistent",
                             task_state=None, compact=False, context_epoch=None, method="hook", workspace=None, **kwargs):
        from .runtime import ContractError
        if delivery not in {"persistent", "ephemeral"} or method not in {"hook", "mcp"}:
            raise ContractError("invalid work delivery or method")
        if kwargs.get("expected_epoch") is not None:
            self.assert_session_epoch(kwargs["expected_epoch"])
        if kwargs.get("context_handle"):
            self.access_context(project, kwargs["context_handle"])
        context_epoch = int(context_epoch or 0)
        observer = checkout_key(workspace) if workspace else None
        now, count = time.time(), 0
        for item in items[:20]:
            if not isinstance(item, dict) or not all(key in item for key in ("memory_id", "revision", "source_version")):
                continue
            if self.db.execute(f"SELECT 1 FROM work_memories m WHERE m.project=? AND m.id=? "
                               f"AND NOT ({_available_memory_sql('m')})", (project, item["memory_id"])).fetchone():
                if method == "mcp":
                    raise ContractError("work source invalidated; search again")
                continue
            observed_files = item.get("file_state")
            file_state = None
            self.db.execute("SAVEPOINT work_file_exposure_delivery")
            try:
                previous = self.db.execute("SELECT file_state FROM work_exposures WHERE project=? AND conversation=? AND agent=? AND memory_id=?",
                                           (project, conversation, agent_id or "", item["memory_id"])).fetchone()
                known = json.loads(previous["file_state"]) if previous and previous["file_state"] else {}
                if not isinstance(known, dict):
                    known = {}
                schedule = self.db.execute("SELECT primary_checkout,file_states,uncertainty_token FROM work_file_check_schedule "
                    "WHERE project=? AND conversation=? AND agent=? AND memory_id=?",
                    (project, conversation, agent_id or "", item["memory_id"])).fetchone()
                primary = schedule["primary_checkout"] if schedule else None
                if not isinstance(primary, str) or not re.fullmatch(r"[0-9a-f]{64}", primary):
                    primary = None
                from .work_notice_delivery import canonical_file_states, file_delivery_state
                saved = canonical_file_states(schedule["file_states"] if schedule else None,
                                              baseline=known, primary=primary, retain_views=True)
                covered = {key[65:] if primary and key.startswith(primary + ":") else key for key in saved}
                # A malformed or partial auxiliary receipt cannot delete an
                # already displayed core baseline. Unknown identity stays
                # unknown until that exact path is actually shown again.
                for key, fingerprint in known.items():
                    if key not in covered:
                        canonical = key if re.match(r"^[0-9a-f]{64}:.+", key) else "legacy:" + key
                        saved[canonical] = {"fingerprint": fingerprint, "status": "unknown"}
                if isinstance(observed_files, dict):
                    from .work_notice_delivery import file_state_key
                    for file in item.get("files", ()):
                        if not isinstance(file, dict) or not isinstance(file.get("checkout_key"), str):
                            continue
                        key = file_state_key(file, observed_files)
                        if key not in observed_files:
                            continue  # A budget-omitted path cannot establish a new delivered version.
                        canonical = _file_focus_key(file)
                        if key == file["relative_path"]:
                            primary = file["checkout_key"]
                            saved.pop("legacy:" + key, None)
                        old = saved.pop(canonical, {})
                        status = file.get("current_version", {}).get("status", file.get("current_version_status",
                            "stat_observed" if not file.get("version_unverified") and type(file.get("version_changed")) is bool else "unknown"))
                        saved[canonical] = file_delivery_state(observed_files[key], status, old, observer)
                    saved = dict(list(saved.items())[-WORK_EXPOSURE_FILE_CHECK_LIMIT:])
                    # Keep the legacy presentation keys while persisting the
                    # independent checkout identity in the additive receipt.
                    projected = {}
                    for canonical, value in saved.items():
                        key = canonical[len("legacy:"):] if canonical.startswith("legacy:") else (
                            canonical[65:] if primary and canonical.startswith(primary + ":") else canonical)
                        projected[key] = value["fingerprint"]
                    file_state = _json(projected)
                self.db.execute("INSERT INTO work_exposures(project,conversation,agent,memory_id,revision,source_version,context_epoch,task_key,delivery,method,created,file_state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(project,conversation,agent,memory_id) DO UPDATE SET revision=excluded.revision,source_version=excluded.source_version,context_epoch=excluded.context_epoch,task_key=excluded.task_key,delivery=excluded.delivery,method=excluded.method,created=excluded.created,file_state=COALESCE(excluded.file_state,work_exposures.file_state)",
                    (project, conversation, agent_id or "", item["memory_id"], item["revision"], item["source_version"],
                     context_epoch, _exposure_task_key(task_state), delivery, method, now, file_state))
                prior = schedule["uncertainty_token"] if schedule else None
                # A new display or explicit read supersedes a pathless recheck.
                token = item.get("_uncertainty_token") or (None if str(prior).startswith(("summary:", "outside:")) else prior)
                if method == "hook" and delivery == "persistent" and not agent_id and item.get("_uncertainty_token"):
                    from .work_notice_delivery import merge_identity_receipt
                    token = merge_identity_receipt(prior, token, observer)
                self.db.execute("INSERT INTO work_file_check_schedule(project,conversation,agent,memory_id,primary_checkout,file_states,uncertainty_token) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(project,conversation,agent,memory_id) DO UPDATE SET "
                    "primary_checkout=excluded.primary_checkout,file_states=excluded.file_states,uncertainty_token=excluded.uncertainty_token",
                    (project, conversation, agent_id or "", item["memory_id"], primary, _json(saved), token))
            except sqlite3.Error:
                self.db.execute("ROLLBACK TO work_file_exposure_delivery")
                continue  # Both receipts remain pending; optional failure cannot acknowledge a version.
            finally:
                self.db.execute("RELEASE work_file_exposure_delivery")
            count += 1
        # 只保留展示台账；不改变工作记录或现有知识采用状态。
        self.db.execute("DELETE FROM work_exposures WHERE project=? AND conversation=? AND agent=? AND memory_id NOT IN (SELECT memory_id FROM work_exposures WHERE project=? AND conversation=? AND agent=? ORDER BY created DESC,memory_id DESC LIMIT 100)",
            (project, conversation, agent_id or "", project, conversation, agent_id or ""))
        try:
            self.db.execute("DELETE FROM work_file_check_schedule WHERE project=? AND conversation=? AND agent=? "
                "AND memory_id NOT IN (SELECT memory_id FROM work_exposures WHERE project=? AND conversation=? AND agent=?)",
                (project, conversation, agent_id or "", project, conversation, agent_id or ""))
        except sqlite3.Error:
            pass
        return {"recorded": count, "delivery": delivery, "model_read_confirmed": False}

    def work_exposure_updates(self, project, conversation, agent_id=None, limit=3, *, workspace=None,
                              _notice_gate=None, _focus_paths=(), _focus_query="", context_epoch=None,
                              _passive_tool=False):
        from .work_notice_delivery import mark_file_transition, canonical_file_states, pending_source_risk
        summary_gaps, risks, ordinary = [], [], []
        from .work_file_rotation import FileCheckRotation
        # Hook recall must stay read-only, including schedule maintenance.
        # A direct check without a delivery transaction owns its own writer.
        snapshot = _snapshot if _notice_gate is not None else _write_snapshot
        with snapshot(self):
            owner = (project, conversation, agent_id or "")
            rows = self.db.execute("SELECT m.*,x.source_version AS shown_version,x.file_state AS shown_file_state,"
                                   "x.task_key AS shown_task,x.method AS shown_method,x.delivery AS shown_delivery "
                                   "FROM work_exposures x "
                                   "JOIN work_memories m ON m.project=x.project AND m.id=x.memory_id "
                                   "WHERE x.project=? AND x.conversation=? AND x.agent=? ORDER BY x.created DESC LIMIT ?",
                                   (project, conversation, agent_id or "", WORK_EXPOSURE_OWNER_LIMIT)).fetchall()
            rotation = FileCheckRotation(self, owner)
            schedule = rotation.load(rows)
            # Source validity is checked for the retained owner before file
            # rotation or result limits. Cache only this SQLite snapshot;
            # final delivery independently revalidates the selected items.
            source_cache = {}
            projections = {row["id"]: self._work_source_item(project, row, _source_cache=source_cache) for row in rows}
            pending = {row["id"] for row in rows if projections[row["id"]][2]
                       and projections[row["id"]][0]["source_version"] != row["shown_version"]}
            rows = sorted(rows, key=lambda row: row["id"] not in pending)
            risk_slots = min(len(pending), max(1, limit - 1)) if pending else 0
            roots = file_workspace_roots(self, project, workspace) if workspace else []
            primary = next((root["checkout_key"] for root in roots if root.get("primary")), None)
            versions = {}
            task = self.task(project, conversation)
            focus_id = (task.get("id") if task and not agent_id and _notice_gate is not None
                        and _notice_gate.delivery == "persistent" else None)
            focus_query = (_focus_query + "\n" + task.get("goal", "")).casefold() if focus_id else ""
            if context_epoch is None:
                if agent_id:
                    context = self.db.execute("SELECT epoch FROM subagent_contexts WHERE project=? AND conversation=? AND agent=?",
                                              (project, conversation, agent_id)).fetchone()
                else:
                    context = self.db.execute("SELECT epoch FROM contexts WHERE project=? AND conversation=?",
                                              (project, conversation)).fetchone()
                context_epoch = context[0] if context else 0
            uncertainty_scope = [(_exposure_task_key(task) if focus_id else _task_key(task)),
                                 self.session_epoch(), context_epoch, primary, self.host_scope]
            for row in rows:
                if projections[row["id"]][0]["state"] == "invalidated":
                    continue
                source_risk = row["id"] in pending
                if source_risk and len(risks) >= limit:
                    continue
                fallback = json.loads(row["shown_file_state"]) if row["shown_file_state"] else {}
                stored = schedule.get(row["id"], {})
                states = canonical_file_states(stored.get("file_states"), baseline=fallback,
                                               primary=stored.get("primary_checkout"), observer=primary)
                if not states:
                    states = {key: {"fingerprint": value, "status": "unknown"} for key, value in fallback.items()
                              if re.match(r"^[0-9a-f]{64}:.+", key)}
                old_files, old_status = {}, {}
                for canonical, value in states.items():
                    key = canonical[65:] if primary and canonical.startswith(primary + ":") else canonical
                    old_files[key], old_status[key] = value["fingerprint"], value["status"]
                cost = min(WORK_EXPOSURE_FILE_CHECK_LIMIT, len(old_files))
                can_check = workspace and not source_risk and cost <= WORK_EXPOSURE_CALLBACK_FILE_LIMIT - len(versions)
                item = self._work_item(project, row, workspace=workspace if old_files and can_check else None,
                                       file_paths=list(old_files), _previous_file_state=old_files,
                                       _file_versions=versions, _file_roots=roots, _notice_gate=_notice_gate,
                                       _source_projection=projections[row["id"]], _include_source_risk=True)
                item["_previous_file_status"] = old_status
                if fallback and not old_files:
                    item["file_observation"] = {"complete": False, "checked_count": 0,
                        "total_count": len(fallback), "reason": "file_identity_unavailable"}
                    item["files"], item["file_state"] = [], None
                elif old_files and not can_check:
                    item["file_observation"] = {"complete": False, "checked_count": 0,
                        "total_count": len(old_files), "reason": "source_risk_notice" if source_risk else "file_check_budget"}
                elif len(states) < len(fallback):
                    item["file_observation"] = {"complete": False, "checked_count": len(states),
                        "total_count": len(fallback), "reason": "file_identity_unavailable"}
                if can_check and old_files:
                    rotation.checked.append(row["id"])
                mark_file_transition(item, old_files)
                prior = stored.get("uncertainty_token")
                if _notice_gate is not None and item.get("file_observation"):
                    _notice_gate.resolve_pathless_update(item, prior)
                if item.get("file_observation", {}).get("reason") == "file_identity_unavailable":
                    covered = {key[65:] if stored.get("primary_checkout") and key.startswith(stored["primary_checkout"] + ":")
                               else key for key in states}
                    unresolved = {key: value for key, value in fallback.items() if key not in covered}
                    repeated = _identity_reminder(item, row, stored, unresolved, uncertainty_scope,
                        focus_id=focus_id, focus_paths=_focus_paths, query=focus_query)
                    # The warning covers only the missing identity. Another
                    # known path on this receipt may have just changed.
                    if repeated and not item["_changed_file_paths"] and item["source_version"] == row["shown_version"]:
                        if (_passive_tool and _focus_paths and not source_risk and old_files and can_check
                                and _retained_summary_gap(item, row, stored, unresolved, primary, focus_id)
                                and not _gap_in_focus(unresolved, _focus_paths, focus_query)
                                and any(primary + ":" + path in _focus_paths for path in old_files)):
                            _notice_gate.passive_summary_gaps[row["id"]] = unresolved
                        continue
                    if _retained_summary_gap(item, row, stored, unresolved, primary, focus_id):
                        if item["_changed_file_paths"]:
                            # A visible change may share wording only with the same
                            # change in this delivery. Never use the passive gate.
                            item["_summary_gap"] = "mixed"
                        elif not _gap_in_focus(unresolved, _focus_paths, focus_query):
                            if len(summary_gaps) < limit and not _notice_gate.summary_gap_shown():
                                item["_summary_gap"] = "passive"
                                summary_gaps.append(item)
                            continue
                file_changed = bool(item.get("file_state_changed"))
                source_changed = item["source_version"] != row["shown_version"]
                item["_pending_source_risk"] = source_risk and source_changed
                if source_changed:
                    item["source_changed"] = True
                if source_changed or file_changed:
                    if _notice_gate is not None and _notice_gate.deferred(item):
                        continue  # Deferred ordinary notices cannot occupy a risk update's slot.
                    if (_passive_tool and focus_id and not source_changed
                            and _defer_scratch_notice(row, item, task, old_files, _focus_paths, focus_query, _notice_gate)):
                        continue
                    repeated = (focus_id and str(prior).startswith("summary:")
                                and prior == _notice_gate.summary_uncertainty_token(item))
                    if _unrelated_prior_notice(row, item, focus_id, _focus_paths, focus_query,
                                               repeated_summary=repeated, task=task, observer=primary,
                                               fresh_query=_notice_gate.fresh_query if focus_id else None,
                                               previous_checkout=stored.get("primary_checkout")):
                        # The original baseline remains pending. Independent
                        # query/file recall can still select this source.
                        continue
                    if pending_source_risk(item):
                        risks.append(item)
                    else:
                        ordinary.append(item)
                    if ((not pending and len(ordinary) >= limit)
                            or (pending and len(risks) >= risk_slots and len(ordinary) >= limit - risk_slots)
                            or (limit == 1 and risks)):
                        break
            if _notice_gate is None:
                rotation.commit()
            else:
                _notice_gate.file_rotation = rotation
        if ordinary and risks and limit > 1:
            selected = risks[:risk_slots]
            return (selected + ordinary + summary_gaps)[:limit]
        return (risks + ordinary + summary_gaps)[:limit]

    def _previous_stage_row(self, project, reader, transition):
        """Check only the last public delivery before this task, never search back past a correction."""
        try:
            return self._latest_stage_match(project, reader, transition)
        except (sqlite3.Error, KeyError, TypeError, ValueError, RecursionError):
            # An optional index cannot take down the strict matches or risk notices.
            return None

    def _latest_stage_match(self, project, reader, transition):
        conversation, agent, task, revision, assignment = reader.binding
        if agent or assignment or not task or not reader.checkout:
            return None
        # Bound the window *before* filtering. Several phase updates and tool
        # receipts may separate two deliveries, even in a very large project.
        row = self.db.execute(
            "WITH recent AS (SELECT rowid AS n FROM work_memories "
            "WHERE project=? AND conversation=? AND created>? ORDER BY created DESC,rowid DESC LIMIT 16), "
            "last_report AS (SELECT m.* FROM recent r CROSS JOIN work_memories m ON m.rowid=r.n "
            " WHERE m.agent IS NULL AND m.event_id IS NOT NULL "
            " AND json_extract(m.body,'$.type') IN ('public_summary','user_correction') "
            " ORDER BY m.created DESC,r.n DESC LIMIT 1) "
            "SELECT m.*,0 AS history_only,e.created=m.created AND e.capture_digest=m.source_hash AS same_capture "
            "FROM last_report m JOIN events e ON e.project=m.project AND e.id=m.event_id "
            "WHERE m.created<(SELECT updated FROM task_snapshots WHERE project=? AND conversation=? AND id=? AND revision=?) "
            "AND m.workspace_key=? AND m.task_id<>? AND e.type='Stop' AND e.task_status='delivered' "
            "AND e.conversation=m.conversation AND e.agent IS NULL AND e.assignment_id IS NULL "
            "AND e.task_id=m.task_id AND e.task_revision=m.task_revision "
            "AND e.task_write_version=json_extract(m.body,'$.task_write_version') AND " + _available_memory_sql("m"),
            (project, conversation, time.time() - BACKGROUND_SUMMARY_AGE, project, conversation,
             task, revision, reader.checkout, task)).fetchone()
        if row is None:
            return None
        if transition is None:
            # Identity check for a direct match only. Its own validated
            # opening segment can account for local preview clipping.
            return row if row["same_capture"] else None
        body = _body_projection(row)
        if (not isinstance(body, dict) or body.get("assignment_id")
                or not isinstance(body.get("coverage"), dict)
                or body["coverage"].get("full_original_available") is not True
                or not isinstance(body.get("title"), str) or not isinstance(body.get("summary"), str)):
            return None
        if transition.matches(body):
            return row

    def work_context_items(self, project, conversation, query="", *, workspace=None, raw=None,
                           agent_id=None, limit=3, task_state=None, delivery="persistent", compact=False,
                           context_epoch=None, file_only=False, exclude_event_id=None, handoff_only=False,
                           allow_unfocused_history=True, conclusion_max_chars=80, applicability_query="",
                           _notice_gate=None, _transition=None, _recovery_stage=None):
        if not _config(self)["enabled"] or not _config(self)["automatic_context"]:
            return []
        with _snapshot(self):
            name, args = _tool(raw or {})
            roots = file_workspace_roots(self, project, workspace) if workspace else []
            root_paths = {root["checkout_key"]: root["path"] for root in roots}
            observer = next((root["checkout_key"] for root in roots if root.get("primary")), None)
            root_keys = list(root_paths)
            root_marks = ",".join("?" for _ in root_keys)
            links = (file_links_from_payload(name, args, workspace, observe_version=False, roots=roots)
                     if workspace and not handoff_only else [])
            result = self.work_exposure_updates(project, conversation, agent_id, limit=limit, workspace=workspace,
                                                _notice_gate=_notice_gate, _focus_query=applicability_query or query,
                                                context_epoch=context_epoch,
                                                _passive_tool=file_only and not compact,
                                                _focus_paths={_file_focus_key(link) for link in links})
            if not handoff_only and not links and not query.strip() and workspace and not file_only:
                # AG 下一次 invocation 无工具参数，仅使用本会话/agent近期明确目标。
                filters, parameters = "", [project, conversation, agent_id, *root_keys]
                if isinstance(task_state, dict) and task_state.get("id"):
                    filters += " AND e.task_id=? AND e.task_revision=?"
                    parameters.extend((task_state["id"], task_state.get("revision")))
                if isinstance(task_state, dict) and task_state.get("assignment_id"):
                    filters += " AND e.assignment_id=?"
                    parameters.append(task_state["assignment_id"])
                recent = self.db.execute("SELECT l.* FROM work_file_links l JOIN events e ON e.project=l.project AND e.id=l.event_id WHERE l.project=? AND e.conversation=? AND e.agent IS ? AND l.checkout_key IN (" + root_marks + ")" + filters + " ORDER BY e.created DESC LIMIT 3",
                                         parameters).fetchall()
                links = [dict(row) for row in recent]
                if self.host in {"antigravity", "dsh"} and not agent_id:
                    trajectory_table = "antigravity_trajectories" if self.host == "antigravity" else "dsh_sessions"
                    trajectory = self.db.execute(f"SELECT generation FROM {trajectory_table} WHERE project=? AND conversation=?",
                                                 (project, conversation)).fetchone()
                    if trajectory and isinstance(task_state, dict) and task_state.get("id"):
                        hints = self.db.execute(
                            "SELECT l.* FROM work_file_hints h JOIN work_file_links l ON l.project=h.project "
                            "AND l.event_id=h.event_id AND l.checkout_key=h.checkout_key AND l.path_key=h.path_key "
                            "JOIN events e ON e.project=h.project AND e.id=h.event_id "
                            "WHERE h.project=? AND e.conversation=? AND e.agent IS NULL AND h.checkout_key IN (" + root_marks + ") "
                            "AND h.context_task_key=? AND h.session_epoch=? AND h.generation=? "
                            "ORDER BY h.created DESC LIMIT 3",
                            (project, conversation, *root_keys, _task_key(task_state),
                             self.session_epoch(), trajectory["generation"])).fetchall()
                        links = [dict(row, task_affinity="context_only") for row in hints] + links
            if file_only and not links:
                return result[:limit]
            # Only a known task revision and its own worker may retain an
            # older conclusion. Progress writes do not change that identity.
            task = task_state if isinstance(task_state, dict) else {}
            binding = (conversation, agent_id, task.get("id"), task.get("revision"), task.get("assignment_id"))
            # The initial goal can expose the same clipped claim. Keep its
            # qualifiers, but reserve reordering for actual recovery inputs.
            reader = _WorkReader(binding, observer, compact and not links,
                                 _recovery_stage if compact or delivery == "ephemeral" else None,
                                 protect_preview=bool(_recovery_stage))
            row_gate = None
            if _notice_gate is not None and _notice_gate.delivery == "persistent":
                focus_paths = {_file_focus_key(link) for link in links}
                def row_gate(row):
                    item = self._work_item(project, row, workspace=workspace,
                        file_paths=[_file_focus_key(link) for link in links[:3]], _include_source_risk=True)
                    _notice_gate.annotate(item)
                    if (not agent_id and item.get("_same_exposed_source") and item.get("file_state_unverified")
                            and _passive_foreign_write(row, item, task.get("id"), observer, focus_paths,
                                                       _notice_gate.fresh_query)):
                        return False
                    return not _work_source_recheck(item) and not _notice_gate.deferred(item)
            rows = []
            for link in links[:3]:
                rows.extend(self._work_search_rows(project, query[:8000],
                    file_path=str(Path(root_paths[link["checkout_key"]]) / link["relative_path"]), workspace=workspace, limit=limit,
                    exclude_event_id=exclude_event_id, automatic=True, _row_gate=row_gate, _reader=reader))
            if not links and not handoff_only and (query.strip() or allow_unfocused_history):
                # 缺少当前请求时不猜历史焦点。空查询只恢复本会话；跨会话
                # 资料必须通过实际问题召回或明确文件关联，不能仅按新近程度。
                rows = self._work_search_rows(project, query, limit=limit,
                    conversation=None if query.strip() else conversation, agent_id=agent_id, task_state=task_state,
                    exclude_event_id=exclude_event_id, automatic=True, _row_gate=row_gate, _reader=reader)
            # All linked files share one fallback, even when each path has
            # its own lookup. An old pointer cannot reserve a handoff slot.
            current_rows = [row for row in rows if not row["history_only"]]
            rows = current_rows or rows[:1]
            # A query that cannot represent every identity is not a blank query.
            # Its compact-only lane never infers files or falls back to other
            # conversations. Reserve one healthy current-task handoff so ordinary
            # matches cannot fill every slot before phase recovery is considered.
            handoff_scopes = {}
            query_match_first = bool(query.strip() and current_rows and not handoff_only)
            # Only background from outside the active task may yield its
            # first slot to a pending handoff. Keep explicit file lookups,
            # corrections, constraints and requested history in front.
            background = False
            if reader.compact and query_match_first and observer and task.get("id"):
                from .knowledge_index import _exact_anchors, _specific_anchor
                lead = _body_projection(rows[0])
                background = (_work_priority(lead) < 4 and _request_history_topic(query) is None
                              and not reader.owns(rows[0], lead)
                              and not any(_specific_anchor(anchor) for anchor in _exact_anchors(query)))
            if compact and not file_only and (limit > 1 or not query_match_first or background):
                handoffs = self._work_search_rows(project, "", workspace=workspace, limit=20,
                    conversation=conversation, agent_id=agent_id, task_state=task_state,
                    exclude_event_id=exclude_event_id, automatic=True, handoff=True)
                for row in sorted(handoffs, key=lambda row: (row["created"], row["id"]), reverse=True):
                    item = self._work_item(project, row, workspace=workspace)
                    if not self._work_handoff_usable(item):
                        continue
                    if background:
                        from .work_handoff import needs_recovery, select_handoff_preview
                        preview = select_handoff_preview(_body_projection(row).get("summary", ""))
                        query_match_first = not needs_recovery(preview)
                    handoff_scopes[row["id"]] = {
                        "workspace_key": checkout_key(workspace), "conversation": conversation,
                        "agent": agent_id, "task_id": task_state["id"],
                        "task_revision": task_state.get("revision"),
                        "assignment_id": task_state.get("assignment_id"),
                    }
                    others = [other for other in rows if other["id"] != row["id"]]
                    if query_match_first and rows[0]["id"] != row["id"]:
                        rows = others[:1] + [row] + others[1:]
                    else:
                        rows = [row] + others
                    break
            # A previous phase is a history lookup, never a current-task handoff.
            # Keep strict matches with current evidence, constraints and corrections ahead of it.
            prior_index = None
            if (_transition and not (file_only or links or handoff_only or agent_id)
                    and not _request_history_topic(query) and len(result) < limit):
                prior = self._previous_stage_row(project, reader, _transition)
                if prior is not None and prior["event_id"] != exclude_event_id:
                    before, background_rows = [], []
                    for match in rows:
                        if match["id"] == prior["id"]:
                            continue
                        body = _body_projection(match)
                        protected = (reader.owns(match, body) or _work_priority(body) >= 4
                                     or has_constraint(body.get("summary", "")))
                        (before if protected else background_rows).append(match)
                    if not any(match["id"] == prior["id"] for match in rows):
                        prior_index = prior["id"]
                    rows = before + [prior] + background_rows
            rows, prepared = self._work_prefer_complete_ag_delivery(project, rows, workspace=workspace,
                file_paths=[_file_focus_key(link) for link in links[:3]], query=query,
                handoff_scopes=handoff_scopes)
            seen = {item["memory_id"] for item in result}
            public_messages = set()
            stage_delivery = None
            for row in rows:
                body = _body_projection(row)
                parent = body.get("public_message_id")
                if _metadata_only_write(body) or compact and parent and parent in public_messages:
                    continue
                handoff_scope = handoff_scopes.get(row["id"])
                preview_query = None if handoff_scope else query
                if not _work_version_applicable(body, applicability_query or preview_query, workspace,
                                                handoff=bool(handoff_scope)):
                    continue
                item = prepared.get(row["id"])
                if item is None:
                    item = self._work_item(project, row, workspace=workspace,
                        file_paths=[_file_focus_key(link) for link in links[:3]], preview_query=preview_query)
                if item.get("file_projection_incomplete"):
                    continue
                if item.get("published_knowledge_risk") or item.get("candidate_reference_risk"):
                    continue  # Existing exposures receive a neutral update through the separate notice lane.
                if _work_source_recheck(item):
                    # Diagnostic recall can return a neutral identity. An
                    # automatic consumer must use the separate warning lane.
                    if _notice_gate is not None:
                        continue
                    item.update(title="工作历史来源需复核", summary="", reference_status="source_recheck",
                                automatic_eligible=False)
                item["_preview_query"] = preview_query
                if row["id"] == prior_index:
                    if not self._work_handoff_usable(item) or _work_file_risk(item):
                        continue
                    item["_previous_stage"] = (reader, _transition)
                    item["summary"] = ""
                if handoff_scope:
                    if not self._work_handoff_usable(item):
                        continue
                    from .work_handoff import select_handoff_preview
                    item["summary"] = select_handoff_preview(body.get("summary", ""))
                    item["_handoff_scope"] = handoff_scope
                    item["reference_role"] = "task_handoff"
                elif row["history_only"] and not _work_source_recheck(item):
                    _history_pointer(item, row["history_stage"] if "history_stage" in row.keys() else None)
                elif "replaced_by" in row.keys() and row["replaced_by"] == stage_delivery:
                    _history_pointer(item, row["history_stage"])
                elif "guarded_stage" in row.keys():
                    item["_guarded_stage"] = row["guarded_stage"]
                if any(link.get("task_affinity") == "context_only" for link in links):
                    item["task_affinity"] = "context_only"
                if item["memory_id"] in seen:
                    continue
                previous = self.db.execute("SELECT * FROM work_exposures WHERE project=? AND conversation=? AND agent=? AND memory_id=?",
                                            (project, conversation, agent_id or "", item["memory_id"])).fetchone()
                previous_files = json.loads(previous["file_state"]) if previous and previous["file_state"] else {}
                current_files = item["file_state"] or {}
                from .work_notice_delivery import mark_file_transition, displayed_file_baseline
                previous_files = displayed_file_baseline(self, project, conversation, agent_id, item, previous_files,
                                                         observer)
                mark_file_transition(item, previous_files)
                file_changed = bool(item.get("file_state_changed"))
                file_unseen = bool(current_files) and any(path not in previous_files for path in current_files)
                if (previous and delivery == "persistent" and not compact and previous["source_version"] == item["source_version"]
                        and not file_changed and previous["context_epoch"] == int(context_epoch or 0)
                        and (not file_unseen or (_notice_gate is not None and _only_retained_companions(
                            item, _notice_gate.passive_summary_gaps.get(row["id"]), observer)))
                        and _same_exposure_task(previous["task_key"], task_state)):
                    # A past short index is not proof that a complete labelled
                    # conclusion was delivered. Only the context renderer asks
                    # for this upgrade; its actual-card fingerprints still
                    # suppress already-covered content without resetting scope.
                    expanded = (_work_conclusion_preview(body.get("summary", ""), preview_query, conclusion_max_chars)
                                if _work_conclusion_upgrade_eligible(item, preview_query, conclusion_max_chars)
                                else None)
                    if not expanded or len(expanded) <= 80:
                        continue
                if _notice_gate is not None and _notice_gate.deferred(item):
                    continue
                if (compact and not agent_id and delivery == "persistent" and len(result) < 2
                        and not (links or handoff_only or handoff_scope or file_changed or file_unseen)
                        and previous and item.get("reference_status") != "historical" and self._work_handoff_usable(item)):
                    from .compact_progress import repeated_background
                    if repeated_background(previous, item, body, task_state, context_epoch, first=not result):
                        item["_previous_background_at"] = previous["created"]
                result.append(item)
                seen.add(item["memory_id"])
                if "stage_delivery" in row.keys():
                    stage_delivery = row["stage_delivery"]
                    item["_stage_delivery"] = (reader, stage_delivery)
                if parent:
                    public_messages.add(parent)
                if len(result) >= limit:
                    break
            from .work_notice_delivery import pending_source_risk
            return sorted(result, key=lambda item: not pending_source_risk(item))[:limit]

    def _work_prefer_complete_ag_delivery(self, project, rows, *, workspace, file_paths, query, handoff_scopes):
        """Deduplicate a proven short Post/Stop pair inside the existing recall pool.

        Long or segmented records stay separate. No new recall, broad semantic
        equivalence or persistent coverage is inferred, and risk notices are not
        part of this optional candidate selection.
        """
        from .runtime import digest
        if not any('"proven_public_response_event"' in row["body"] for row in rows):
            return rows, {}
        # These bodies establish the original native digest relationship.
        # Presentation masking happens in _work_item/final validation, never
        # before comparing retained evidence identities.
        bodies = {row["id"]: json.loads(row["body"]) for row in rows}
        prepared, replacements = {}, {}

        def single(body):
            coverage = body.get("coverage", {})
            return (isinstance(coverage, dict) and body.get("type") == "public_summary"
                and isinstance(body.get("summary"), str)
                and coverage.get("segments", 1) == 1 and not coverage.get("truncated")
                and coverage.get("full_original_available") is True)

        def usable(row):
            if row["id"] not in prepared:
                prepared[row["id"]] = self._work_item(project, row, workspace=workspace,
                    file_paths=file_paths, preview_query=None if row["id"] in handoff_scopes else query)
            item = prepared[row["id"]]
            return ((item.get("completion") != "complete" or self._work_handoff_usable(item))
                and item.get("state") == "reported" and not item.get("source_changed")
                and item.get("automatic_eligible", True) and not item.get("candidate_reference_risk")
                and item.get("files_count") == len(item.get("files", []))
                and all(file.get("version_changed") is False for file in item.get("files", [])))

        for complete in rows:
            body = bodies[complete["id"]]
            proof = body.get("proven_public_response_event")
            if (not isinstance(proof, str) or not re.fullmatch(r"[0-9a-f]{64}", proof)
                    or body.get("completion") != "complete" or not single(body)):
                continue
            parent = self.db.execute("SELECT type,payload,conversation,agent,task_id,task_revision,assignment_id FROM events WHERE project=? AND id=?",
                (project, body.get("public_message_id"))).fetchone()
            source = self.db.execute("SELECT type,payload,conversation,agent,task_id,task_revision,assignment_id FROM events WHERE project=? AND id=?", (project, proof)).fetchone()
            if not parent or parent["type"] != "Stop" or not source or source["type"] != "AntigravityPublicResponse":
                continue
            scope = tuple(complete[key] for key in ("conversation", "agent", "task_id", "task_revision")) + (body.get("assignment_id"),)
            if any(tuple(event[key] for key in ("conversation", "agent", "task_id", "task_revision", "assignment_id")) != scope
                   for event in (parent, source)):
                continue
            final, post = json.loads(parent["payload"]), json.loads(source["payload"])
            if (final.get("proven_public_response_event") != proof or final.get("completion") != "complete"
                    or final.get("source") != "antigravity_public_hook"
                    or final.get("last_assistant_message") != body["summary"]
                    or post.get("public_response_digest") != digest(body["summary"])):
                continue
            for partial in rows:
                previous = bodies[partial["id"]]
                if (previous.get("public_message_id") != proof or previous.get("completion") != "partial"
                        or not single(previous) or previous["summary"] != body["summary"]
                        or _public_boundary(partial, previous) != _public_boundary(complete, body)):
                    continue
                if not usable(complete) or not usable(partial):
                    continue
                newer, older = prepared[complete["id"]], prepared[partial["id"]]
                if newer["files"] != older["files"] or newer["file_state"] != older["file_state"]:
                    continue
                replacements[partial["id"]] = complete
        result, seen = [], set()
        for row in rows:
            selected = replacements.get(row["id"], row)
            if selected["id"] not in seen:
                result.append(selected)
                seen.add(selected["id"])
        return result, prepared

    @staticmethod
    def _work_handoff_usable(item):
        """Only healthy complete observations may restore a phase as background."""
        return (item.get("type") in {"public_summary", "work_summary"}
                and item.get("completion") == "complete"
                and not item.get("coverage", {}).get("truncated")
                and item.get("coverage", {}).get("segments", 1) == 1
                and item.get("state") in {"reported", "model_reported"}
                and not item.get("source_changed")
                and not item.get("candidate_reference_risk")
                and item.get("automatic_eligible", True)
                and not any(file.get("version_changed") is True for file in item.get("files", [])))

    def work_rebuild(self, project, workspace, *, cursor=None, limit=100):
        from .runtime import ContractError
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ContractError("work rebuild limit must be 1..1000")
        after = (0, "")
        phase = "events"
        if cursor not in (None, 0, ""):
            try:
                after = json.loads(cursor) if isinstance(cursor, str) else cursor
                if isinstance(after, dict):
                    if set(after) != {"phase", "after"} or after["phase"] != "summaries":
                        raise ValueError()
                    phase, after = "summaries", after["after"]
                if (not isinstance(after, (list, tuple)) or len(after) != 2 or isinstance(after[0], bool)
                        or not isinstance(after[0], (int, float)) or not isinstance(after[1], str)):
                    raise ValueError()
            except (TypeError, ValueError):
                raise ContractError("invalid work rebuild cursor")
        binding = self._shared_worktree(workspace)
        workspace_key = checkout_key(workspace)
        registered_key = checkout_key(binding["workspace"]) if binding else workspace_key
        with _write_snapshot(self):
            paths = self.db.execute("SELECT path FROM project_paths WHERE project=?", (project,)).fetchall()
            if registered_key not in {checkout_key(row[0]) for row in paths}:
                raise ContractError("work rebuild workspace belongs to another project")
            rows = (self.db.execute("SELECT * FROM events WHERE project=? AND (created>? OR created=? AND id>?) ORDER BY created,id LIMIT ?",
                                   (project, after[0], after[0], after[1], limit + 1)).fetchall()
                    if phase == "events" else [])
            indexed, reindexed, skipped = 0, 0, 0
            for row in rows[:limit]:
                payload = json.loads(row["payload"])
                recorded_workspace = payload.get("cwd", payload.get("workspace"))
                recorded_checkout = self.db.execute("SELECT checkout_key FROM work_event_checkouts WHERE project=? AND event_id=?",
                                                     (project, row["id"])).fetchone()
                # 缺少旧checkout身份不猜；只重建本checkout可确认的已有事件。
                recorded_key = recorded_checkout[0] if recorded_checkout else (
                    checkout_key(recorded_workspace) if recorded_workspace else None)
                if recorded_key == workspace_key:
                    from .work_recovery import restore
                    result = restore(self, project, row["id"], workspace, reindex=True)
                    if result["status"] == "completed":
                        indexed += bool(result.get("indexed"))
                        reindexed += bool(result.get("reindexed"))
                else:
                    skipped += 1
            event_scanned = min(len(rows), limit)
            next_cursor = _json([rows[limit - 1]["created"], rows[limit - 1]["id"]]) if len(rows) > limit else None
            summary_scanned = 0
            if next_cursor is None:
                # 原有事件游标保持不变。事件页完成后进入摘要阶段，派生 FTS 丢失时
                # 仍能从既有工作摘要恢复；不重新调用模型或改写来源快照。
                summary_after = after if phase == "summaries" else (0, "")
                remaining = limit - event_scanned
                summaries = self.db.execute(
                    "SELECT * FROM work_memories WHERE project=? AND event_id IS NULL AND workspace_key=? "
                    "AND (created>? OR created=? AND id>?) ORDER BY created,id LIMIT ?",
                    (project, workspace_key, summary_after[0], summary_after[0],
                     summary_after[1], remaining + 1)).fetchall()
                for summary in summaries[:remaining]:
                    files = [dict(row) for row in self.db.execute(
                        "SELECT DISTINCT l.relative_path FROM work_memory_sources s JOIN work_file_links l "
                        "ON l.project=s.project AND l.event_id=s.event_id WHERE s.project=? AND s.memory_id=? "
                        "AND l.checkout_key=? ORDER BY l.relative_path LIMIT 640",
                        (project, summary["id"], workspace_key))]
                    self._work_index(project, summary["id"], json.loads(summary["body"]), files)
                    reindexed += 1
                    summary_scanned += 1
                if len(summaries) > remaining:
                    last = summaries[remaining - 1] if remaining else None
                    summary_cursor = [last["created"], last["id"]] if last else list(summary_after)
                    next_cursor = _json({"phase": "summaries", "after": summary_cursor})
            return {"scanned": event_scanned + summary_scanned, "events_scanned": event_scanned,
                    "summaries_reindexed": summary_scanned, "indexed": indexed, "reindexed": reindexed,
                    "unknown_checkout_skipped": skipped, "next_cursor": next_cursor,
                    "files_scanned": False, "conversations_scanned": False, "automatic": False}

    def record_work_summary(self, project, summary_id, body, source_snapshots, conversation, task_id=None, task_revision=None):
        from .runtime import ContractError, clean, digest
        if (not isinstance(body, dict) or not isinstance(body.get("title"), str)
                or not 1 <= len(body["title"]) <= 160 or not isinstance(body.get("summary"), str)
                or not 1 <= len(body["summary"]) <= 4000 or not isinstance(source_snapshots, list)
                or not 1 <= len(source_snapshots) <= 40):
            raise ContractError("invalid work summary")
        with _write_snapshot(self):
            sources, rows = [], []
            for snapshot in source_snapshots:
                if not isinstance(snapshot, dict) or not isinstance(snapshot.get("event_id"), str):
                    raise ContractError("invalid work summary source")
                current = self.work_source_snapshot(project, snapshot["event_id"])
                if current["state"] == "invalidated":
                    raise ContractError("work summary source invalidated")
                if (current.get("capture_digest") != snapshot.get("capture_digest")
                        or snapshot.get("source_version") and current["source_version"] != snapshot["source_version"]):
                    raise ContractError("work summary source changed")
                source = self.db.execute("SELECT * FROM work_memories WHERE project=? AND event_id=?",
                                         (project, snapshot["event_id"])).fetchone()
                conversation_scope = body.get("scope") == "conversation" and task_id is None and task_revision is None
                if (source is None or source["conversation"] != conversation
                        or conversation_scope and source["agent"] is not None
                        or not conversation_scope and (source["task_id"] != task_id or source["task_revision"] != task_revision)):
                    raise ContractError("work summary source scope mismatch")
                rows.append(source)
                sources.append(current)
            if len({row["workspace_key"] for row in rows}) != 1 or len({row["agent"] for row in rows}) != 1:
                raise ContractError("work summary mixes checkout or agent identities")
            projected = clean({"type": "work_summary", "title": body["title"], "summary": body["summary"],
                "validation_level": "model_reported", "coverage": {"projection_only": True, "truncated": any(
                    json.loads(row["body"])["coverage"].get("truncated", False) for row in rows)},
                "task_write_version": body.get("task_write_version")})
            projected.update(scope="conversation" if body.get("scope") == "conversation" else "task",
                             execution_authority=False, completion="complete")
            projected["coverage"].update(body.get("coverage", {}))
            memory_id = digest([project, "work_summary", summary_id])[:32]
            fingerprint = digest([projected, sources])
            previous = self.db.execute("SELECT * FROM work_memories WHERE project=? AND id=?", (project, memory_id)).fetchone()
            if previous:
                if previous["source_hash"] != fingerprint:
                    raise ContractError("work summary identity reused with changed content")
                return dict(self._work_item(project, previous), id=memory_id, indexed=False)
            self.db.execute("INSERT INTO work_memories VALUES(?,?,NULL,1,?,?,?,?,?,?,?,?)",
                (project, memory_id, _json(projected), fingerprint, rows[0]["workspace_key"], conversation,
                 task_id, task_revision, rows[0]["agent"], time.time()))
            files = []
            for source in sources:
                self.db.execute("INSERT OR IGNORE INTO work_memory_sources VALUES(?,?,?,?,?)",
                    (project, memory_id, source["event_id"], source["capture_digest"], source["source_version"]))
                files.extend(dict(row) for row in self.db.execute("SELECT relative_path FROM work_file_links WHERE project=? AND event_id=?",
                                                                 (project, source["event_id"])))
            self._work_index(project, memory_id, projected, files, clear_existing=False)
            row = self.db.execute("SELECT * FROM work_memories WHERE project=? AND id=?", (project, memory_id)).fetchone()
            return dict(self._work_item(project, row), id=memory_id, indexed=True)

    def work_memory_status(self, project):
        with _snapshot(self):
            return {"settings": _config(self), "index_version": WORK_INDEX_VERSION,
                    "index_rebuild_pending": self.db.execute("SELECT COUNT(*) FROM work_index_pending WHERE project=?", (project,)).fetchone()[0],
                    "capture_repair_pending": self.db.execute("SELECT COUNT(*) FROM work_capture_pending WHERE project=?", (project,)).fetchone()[0],
                    "memories": self.db.execute("SELECT COUNT(*) FROM work_memories WHERE project=?", (project,)).fetchone()[0],
                    "file_relations": self.db.execute("SELECT COUNT(*) FROM work_file_links WHERE project=?", (project,)).fetchone()[0],
                    "model_summaries": self.db.execute("SELECT COUNT(*) FROM work_memories WHERE project=? AND event_id IS NULL", (project,)).fetchone()[0],
                    "coverage": {"observable_events_only": True, "history_backfill_automatic": False,
                                 "internal_thinking_captured": False, "project_permissions_restored": False}}

    def work_validate_items(self, project, items, workspace=None, *, conclusion_max_chars=80, applicability_query="",
                            _notice_gate=None):
        """最终发送事务中刷新来源状态；不能用旧状态确认当前有效性。"""
        result = []
        for item in items[:20]:
            row = self.db.execute("SELECT * FROM work_memories WHERE project=? AND id=?", (project, item.get("memory_id"))).fetchone()
            if row is not None and row["revision"] == item.get("revision"):
                refresh_notice = isinstance(item.get("file_observation"), dict) and bool(item.get("file_state_changed"))
                current = self._work_item(project, row, workspace=workspace, file_paths=item.get("file_focus"),
                                          preview_query=item.get("_preview_query"), _include_source_risk=True,
                                          _preview_mode="transition" if refresh_notice else "index")
                if current["state"] == "invalidated":
                    continue
                if isinstance(item.get("file_observation"), dict):
                    current["file_observation"] = dict(item["file_observation"])
                if item.get("_uncertainty_token"):
                    current["_uncertainty_token"] = item["_uncertainty_token"]
                if item.get("_summary_gap") and current["source_version"] == item["source_version"]:
                    current["_summary_gap"] = item["_summary_gap"]
                body = _body_projection(row)
                coverage = body.get("coverage", {})
                if body.get("type") == "file_change":
                    from .work_notice_delivery import patch_receipt_text
                    visible = body.get("summary", "")
                    try:
                        visible = json.loads(visible)
                    except (ValueError, TypeError):
                        pass
                    if patch_receipt_text(visible):
                        # Presentation only: a partial visible receipt does not
                        # prove what the original contained or justify a read ack.
                        current["_file_receipt_preview"] = True
                if (isinstance(coverage, dict) and not coverage.get("truncated")
                        and coverage.get("full_original_available") is True
                        and _metadata_only_write(body)):
                    # Internal renderer hint, based on the complete stored
                    # source rather than a possibly shortened card preview.
                    current["_file_receipt_only"] = True
                if item.get("reference_role") == "task_handoff":
                    scope = item.get("_handoff_scope")
                    if (not isinstance(scope, dict) or not self._work_handoff_usable(current)
                            or any(row[field] != scope.get(field) for field in (
                                "workspace_key", "conversation", "agent", "task_id", "task_revision"))
                            or body.get("assignment_id") != scope.get("assignment_id")
                            or not workspace or checkout_key(workspace) != scope["workspace_key"]):
                        continue
                    current["reference_role"] = "task_handoff"
                    current["_handoff_scope"] = scope
                    from .work_handoff import select_handoff_preview
                    current["summary"] = select_handoff_preview(body.get("summary", ""))
                if item.get("task_affinity") == "context_only":
                    current["task_affinity"] = "context_only"
                if item.get("file_state_changed"):
                    current["file_state_changed"] = True
                if _notice_gate is not None:
                    # Files may have changed again since recall. Recompute the
                    # transition against current exposure, not recalled paths.
                    _notice_gate.annotate(current)
                    if refresh_notice and not current.get("source_changed") and not current.get("file_state_changed"):
                        # Another delivery may have covered the transition
                        # during recall. Do not turn it into an unrelated index.
                        continue
                elif (item.get("_pending_source_risk") and current.get("_source_risk_kind")
                      and current["source_version"] == item["source_version"]):
                    current["_pending_source_risk"] = True
                from .work_notice_delivery import pending_source_risk
                if current.get("file_projection_incomplete") and not pending_source_risk(current):
                    continue
                if _work_source_recheck(current) and not pending_source_risk(current):
                    continue
                if (not current.get("source_changed") and not current.get("file_state_changed")
                        and not _work_version_applicable(body, applicability_query or item.get("_preview_query"),
                                                         workspace, handoff=current.get("reference_role") == "task_handoff")):
                    continue
                if item.get("_stage_delivery") and not pending_source_risk(current):
                    # A correction without shared keywords may have arrived
                    # after recall. Recheck the delivery at the output boundary.
                    reader, expected = item["_stage_delivery"]
                    latest = self._previous_stage_row(project, reader, transition=None)
                    if (not latest or latest["event_id"] != expected or not workspace
                            or checkout_key(workspace) != reader.checkout
                            or (row["id"] != latest["id"] and not _same_delivery_preview(
                                (latest, _body_projection(latest)), (row, body), item["_preview_query"]))):
                        continue
                if item.get("_previous_stage"):
                    reader, transition = item["_previous_stage"]
                    prior = self._previous_stage_row(project, reader, transition)
                    if (not prior or prior["id"] != row["id"] or not workspace
                            or checkout_key(workspace) != reader.checkout
                            or not self._work_handoff_usable(current) or _work_file_risk(current)):
                        continue
                    current["summary"] = ""
                elif item.get("reference_status") == "historical":
                    _history_pointer(current, item.get("_history_stage"))
                elif item.get("_guarded_stage"):
                    # Don't quote the progress claim without its qualification.
                    # Use the complete projection or a neutral lookup title; the
                    # renderer can still reject the whole quote on budget.
                    current.update(title=f"第{item['_guarded_stage']}阶段记录（需核对完整原文）", summary="",
                                   _guarded_stage=item["_guarded_stage"])
                    if (coverage.get("full_original_available") and not coverage.get("truncated")
                            and coverage.get("segments", 1) == 1):
                        if len(body["summary"]) <= 80:
                            current["summary"] = body["summary"]
                        elif (_work_conclusion_upgrade_eligible(current, item.get("_preview_query"), conclusion_max_chars)
                              and len(body["summary"]) <= conclusion_max_chars):
                            current["_conclusion_preview"] = body["summary"]
                elif _work_conclusion_upgrade_eligible(current, item.get("_preview_query"), conclusion_max_chars):
                    expanded = _work_conclusion_preview(body.get("summary", ""), item["_preview_query"],
                                                        conclusion_max_chars)
                    if expanded and len(expanded) > 80:
                        # Internal proposal only. The renderer must still fit
                        # the whole encoded card in its remaining shared pool.
                        current["_conclusion_preview"] = expanded
                label = _complete_request_label(body, current)
                if label:
                    current["_complete_request_label"] = label
                if (_notice_gate is not None and body.get("type") == "public_summary" and not row["agent"]
                        and not body.get("assignment_id") and row["task_id"] and row["conversation"]):
                    # Private renderer metadata. Never expose a conversation ID in a card.
                    current["_report_origin"] = row["conversation"]
                result.append(current)
        return result
