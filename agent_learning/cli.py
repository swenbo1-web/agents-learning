from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path
import sys
import time

from .admin import admin_batch, admin_once, admin_drain
from .install import install
from .mcp import Server
from .runtime import ContractError, Runtime, encode


def parser():
    p = argparse.ArgumentParser(description="Agent Learning 本地插件运行端")
    p.add_argument("--home", help="持久数据目录（默认ALP_HOME或用户数据目录）")
    p.add_argument("--workspace", help="当前项目目录；Antigravity首次安装必填，Codex安装时仅绑定可视化面板项目")
    p.add_argument("--host", choices=["codex", "antigravity", "dsh"], default="codex", help="宿主会话与安装配置")
    p.add_argument("--host-instance", default="default", help="受信Runtime命令的宿主实例；安装导出当前固定为default")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    workspaces = sub.add_parser("workspace-list", help="只读列出当前项目明确关联的文件元数据目录；不授予执行权限")
    workspaces.add_argument("--project", help="可选：核对当前工作区的项目身份")
    for command_name in ("workspace-link", "workspace-unlink"):
        workspaces = sub.add_parser(command_name, help="显式关联或撤销项目文件元数据目录；需重载运行端")
        workspaces.add_argument("root", help="准确的绝对checkout根；不会扩展到父目录")
        workspaces.add_argument("--project", required=True, help="workspace-list返回的当前项目身份")
        workspaces.add_argument("--expected-version", required=True, help="workspace-list返回的当前config_version")
        workspaces.add_argument("--confirm", action="store_true", help="明确保存关联配置；不授予执行权限或合并知识")
    updates = sub.add_parser("update-check", help="检查 GitHub Release 版本，只读取公开元数据，不安装代码")
    updates.add_argument("--force", action="store_true", help="跳过常规检查间隔；仍遵守服务端限流")
    updates.add_argument("--reservation", help=argparse.SUPPRESS)
    sub.add_parser("update-status", help="只查看缓存的插件版本状态，不访问网络或知识数据库")
    sub.add_parser("update-notice", help="只查看版本提醒状态，不领取通知或访问知识数据库")
    choice = sub.add_parser("update-choice", help="明确设置稍后提醒、忽略本版或重新提醒；不会执行更新")
    choice.add_argument("choice", choices=["snooze", "ignore", "reset"])
    choice.add_argument("--version", help="选择缓存中的准确新版本")
    choice.add_argument("--snooze-seconds", type=int, default=86400)
    history = sub.add_parser("history-prepare", help="用户显式选择项目历史，读取支持文本并冻结来源；不调用模型")
    history.add_argument("--confirm", action="store_true", help="确认读取明确工作区及选择的额外来源")
    history.add_argument("--conversation-file", action="append", default=[], help="明确选择的对话导出或受支持原生记录")
    history.add_argument("--artifact-dir", action="append", default=[], help="明确选择的项目外 Agent 产物目录")
    history.add_argument("--scan-options", help="扫描上限 JSON 文件；省略使用有限默认值")
    history.add_argument("--mode", choices=["continue", "incremental", "remaining", "full"], default="continue",
                         help="默认先继续未结束批次；增量、补扫及全量扫描需先结束或暂存主审")
    defer = sub.add_parser("history-defer", help="明确暂存历史主审，允许后续增量；保留原始资料与审批权限")
    defer.add_argument("job_id")
    defer.add_argument("--reason", required=True)
    defer.add_argument("--confirm", action="store_true")
    run = sub.add_parser("history-run", help="用户启动或明确续做有限历史整理")
    run.add_argument("job_id")
    run.add_argument("--confirm", action="store_true", help="确认本次有限归档或整理")
    run.add_argument("--allow-review", action="store_true", help="允许已配置管理员执行器调用模型；省略只归档")
    run.add_argument("--auto-reference", action="store_true", help="仅本次批次允许按分级策略发布带来源参考；保留reported，冲突转人工")
    run.add_argument("--max-calls", type=int, default=10, help="本次显式历史整理最多调用次数，默认10，范围0..20")
    run.add_argument("--max-seconds", type=int, default=600, help="本次历史处理时长预算，默认600秒")
    state = sub.add_parser("history-status", help="查看来源覆盖、审阅进度和用量，不启动吸收")
    state.add_argument("--job-id")
    history_worker = sub.add_parser("history-review-worker", help=argparse.SUPPRESS)
    history_worker.add_argument("--request-id", required=True)
    sub.add_parser("history-jobs", help="列出当前项目的有限历史任务摘要")
    sources = sub.add_parser("history-sources", help="分页查看完整来源、未解析及排除清单，不读取原始正文")
    sources.add_argument("job_id")
    sources.add_argument("--section", choices=["sources", "pending", "skipped"], default="sources")
    sources.add_argument("--offset", type=int, default=0)
    sources.add_argument("--limit", type=int, default=20)
    cases = sub.add_parser("history-cases", help="分页定位当前历史批次的案例，避免被旧案例列表遮挡")
    cases.add_argument("job_id")
    cases.add_argument("--offset", type=int, default=0)
    cases.add_argument("--limit", type=int, default=20)
    for name in ("history-cancel", "history-pause"):
        command = sub.add_parser(name, help="停止后续历史整理与回写，保留已发布知识")
        command.add_argument("job_id")
    sub.add_parser("history-skip", help="记录该项目暂不吸收历史；以后仍可明确启动")
    browser = sub.add_parser("browser", help="启动本机知识浏览器；--review 明确开启候选审批")
    browser.add_argument("--port", type=int, default=0)
    browser.add_argument("--open", action="store_true", help="在默认浏览器打开页面")
    browser.add_argument("--project-id", help="选择已有项目；省略按已登记workspace解析")
    browser.add_argument("--review", action="store_true", help="开启候选预览与明确批准、拒绝、暂缓；不自动批准")
    browser.add_argument("--admin-control", action="store_true", help="明确开放管理员设置、模型与共享预算控制；页面由用户开启整理")
    browser.add_argument("--language", choices=["auto", "zh-CN", "en"], default="auto",
                         help="界面语言；auto 跟随浏览器，知识与证据保持原文")
    sub.add_parser("semantic-status", help="查看可选本地向量索引状态，不调用模型")
    semantic = sub.add_parser("semantic-refresh", help="显式调用已配置的本地嵌入模型，增量刷新派生索引")
    semantic.add_argument("--limit", type=int, default=100)
    semantic.add_argument("--rebuild", action="store_true", help="清除此项目当前配置的旧向量后重建")
    protocol = sub.add_parser("evaluation-protocol", help="从评估说明冻结任务、模型、环境与两组执行顺序")
    protocol.add_argument("--spec", required=True)
    protocol.add_argument("--output", required=True)
    evaluation = sub.add_parser("evaluation-run", help="显式运行用户提供的评估adapter；该命令可能调用adapter中的模型")
    evaluation.add_argument("--protocol", required=True)
    evaluation.add_argument("--adapter", required=True)
    evaluation.add_argument("--output", required=True)
    evaluation.add_argument("--timeout-seconds", type=float, default=300)
    report = sub.add_parser("evaluation-report", help="检查成对任务记录并汇总时间、验收与完整用量")
    report.add_argument("--protocol", required=True)
    report.add_argument("--records", required=True)
    report.add_argument("--output")
    effects = sub.add_parser("learning-effects", help="按时间窗查看声明采用与实际工具观察，不推断净节省")
    effects.add_argument("--days", type=int, default=30)
    use = sub.add_parser("knowledge-use", help="记录一次知识采用声明，不增加执行权限")
    use.add_argument("--context-handle", required=True)
    use.add_argument("--knowledge-id", required=True)
    use.add_argument("--knowledge-revision", required=True, type=int)
    use.add_argument("--expected-task-id", required=True)
    use.add_argument("--expected-task-revision", required=True, type=int)
    use.add_argument("--expected-write-version", required=True, type=int)
    use.add_argument("--operation-id")
    use.add_argument("--idempotency-key")
    for name in ("scheduler-status", "scheduler-tick", "scheduler-run"):
        scheduled = sub.add_parser(name, help="持久调度的状态、有界单轮或有界续跑；默认关闭")
        scheduled.add_argument("--all", action="store_true", help="处理同一数据目录已登记项目")
        if name != "scheduler-status":
            scheduled.add_argument("--max-seconds", type=float)
        if name == "scheduler-tick":
            scheduled.add_argument("--max-jobs", type=int)
        if name == "scheduler-run":
            launch = scheduled.add_mutually_exclusive_group()
            launch.add_argument("--worker-token", help=argparse.SUPPRESS)
            launch.add_argument("--check-wake", type=int, help=argparse.SUPPRESS)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", choices=["codex", "antigravity", "dsh"], default=argparse.SUPPRESS)
    serve.add_argument("--role", choices=["worker", "admin"], default="worker")
    serve.add_argument("--context-handle", help="受信显式绑定句柄；Codex可使用ALP_CONTEXT_HANDLE，Antigravity不继承环境句柄")
    serve.add_argument("--plugin-installation", help="Codex项目插件安装目录；在初始化和工具调用前验证当前工作区接入")
    serve.add_argument("--panel-installation", help="Codex可视化面板对应的已验证项目安装目录")
    serve.add_argument("--panel-discovery", action="store_true", help="向Codex宿主目录声明只读UI入口；实际操作仍须当前项目的安装绑定")
    serve.add_argument("--inherit-worktrees", action="store_true", help="仅按宿主当前目录继承经核实的 Git 主项目连接")
    panel = sub.add_parser("panel-serve", help="供原生宿主界面调用的有限JSON控制桥，不执行任意命令")
    panel.add_argument("--installation", required=True, help="当前项目的原生插件安装目录")
    codex_panel = sub.add_parser("codex-panel", help="打开当前项目的本机控制台；不发送对话或调用模型")
    codex_panel.add_argument("--installation", required=True, help="当前项目已验证的Codex插件导出目录")
    codex_panel.add_argument("--port", type=int, default=0, help="本机端口，默认随机分配")
    codex_panel.add_argument("--no-open", action="store_true", help="不自动打开浏览器；不输出私有访问码")
    codex_action = sub.add_parser("codex-action", help="登记宿主可选的本地环境Action，保留原有环境配置")
    codex_action.add_argument("--installation", required=True, help="已绑定当前项目的Codex插件导出目录")
    codex_action.add_argument("--config", help="与该项目Hooks及MCP一致的配置文件；省略沿用ALP_CONFIG")
    codex_action.add_argument("--remove", action="store_true", help="仅移除未被修改的受管Actions环境文件")
    sub.add_parser("codex-upgrade-check", help="刷新共享插件缓存前只读检查 Codex 默认实例，忙或无法确认时返回 3")
    codex_connect = sub.add_parser("codex-connect", help="接线当前项目MCP和宿主级只读面板入口，保留其他配置")
    codex_connect.add_argument("--repair-python", action="store_true", help="显式替换已验证旧连接的Python路径；不接管其他程序或项目")
    codex_connect.add_argument("--installation", required=True, help="已绑定当前项目的Codex插件导出目录")
    codex_connect.add_argument("--config", help="与Hooks一致的Agent Learning配置文件")
    codex_connect.add_argument("--codex-home", help="Codex配置目录；默认CODEX_HOME或~/.codex")
    codex_connect.add_argument("--check", action="store_true", help="只读核对接线，不创建数据或调用模型")
    codex_connect.add_argument("--rolling-from", help="保留同一项目旧安装，为已验证的新副本登记并行接入")
    codex_connect.add_argument("--keep-project-launcher", action="store_true",
                               help="旧工作树仍在运行时保留主项目原启动参数，与 --rolling-from 合用")
    codex_connect.add_argument("--finish-rollout", action="store_true",
                               help="旧连接退出后切换为单版本接线，保留原导出和固定副本")
    codex_connect.add_argument("--offline-rollout", action="store_true",
                               help="仅限确认离线且尚无 Codex 会话记录的并行接线，不能绕过活动或数据库异常")
    codex_connect.add_argument("--all-worktrees", action="store_true",
                               help="旧宿主兼容模式，显式写入各工作树独立配置。通常只需连接主项目")
    codex_connect.add_argument("--consolidate-worktrees", action="store_true",
                               help="备份并移除完全匹配的旧工作树连接文件，保留自定义内容。配合 --check 只读预览")
    bind = sub.add_parser("session-bind", help="本地受信任入口登记宿主会话，不读取账户凭证")
    bind.add_argument("--conversation", required=True)
    bind.add_argument("--agent-id")
    changed = sub.add_parser("account-changed", help="处理真实换号通知，失效旧连接但保留共享知识")
    changed.add_argument("--notification-id", help="可选通知ID，用于重复通知去重")
    task = sub.add_parser("task")
    task.add_argument("--conversation", required=True)
    task.add_argument("--goal", required=True)
    task.add_argument("--scope", help="JSON对象；省略时保留现有范围")
    task.add_argument("--expected-revision", type=int)
    task.add_argument("--expected-task-id")
    task.add_argument("--expected-write-version", type=int)
    task.add_argument("--resume", action="store_true", help="明确恢复非活动任务；不自动恢复执行许可")
    task.add_argument("--new-task", action="store_true")
    task.add_argument("--status", choices=["active", "delivered", "cancelled", "interrupted", "paused"])
    approval = sub.add_parser("execution-approve", help="本地受信入口签发当前任务的执行范围，MCP 不提供此工具")
    approval.add_argument("--conversation", required=True)
    approval.add_argument("--expected-task-id", required=True)
    approval.add_argument("--expected-write-version", required=True, type=int)
    approval.add_argument("--rules", required=True, help="执行规则 JSON 文件")
    feedback = sub.add_parser("feedback")
    feedback.add_argument("--conversation", required=True)
    feedback.add_argument("--summary", required=True)
    feedback.add_argument("--category", default="unknown")
    feedback.add_argument("--event-ref", action="append", default=[])
    feedback.add_argument("--resolution", default="")
    feedback.add_argument("--knowledge-id")
    feedback.add_argument("--knowledge-revision", type=int)
    feedback.add_argument("--feedback-kind", choices=["observation", "counterexample"])
    feedback.add_argument("--idempotency-key", help="同一次反馈重试沿用此键；实际再次发生使用新键")
    feedback.add_argument("--expected-task-id")
    feedback.add_argument("--expected-task-revision", type=int)
    sub.add_parser("problems")
    packet = sub.add_parser("packet")
    packet.add_argument("problem_id")
    packet.add_argument("--offset", type=int, default=0)
    packet.add_argument("--expected-revision", type=int)
    packet.add_argument("--max-chars", type=int)
    packet.add_argument("--section", choices=["events", "task", "target"], default="events")
    sub.add_parser("propose").add_argument("file")
    invalidate = sub.add_parser("event-invalidate", help="停用明确记错的证据事件并保留审计回执")
    invalidate.add_argument("event_id")
    invalidate.add_argument("--reason", required=True)
    invalidate.add_argument("--expected-capture-digest")
    invalidate.add_argument("--confirm", action="store_true")
    publish = sub.add_parser("publish")
    publish.add_argument("candidate_id")
    publish.add_argument("--expected-generation", type=int)
    publish.add_argument("--knowledge-id", help="更新已有知识时指定稳定ID")
    publish.add_argument("--expected-revision", type=int, help="更新已有知识时校验当前active修订")
    revoke = sub.add_parser("revoke", help="按精确修订撤销知识并保存动作回执")
    revoke.add_argument("knowledge_id")
    revoke.add_argument("--expected-revision", type=int, required=True)
    revoke.add_argument("--expected-generation", type=int)
    revoke.add_argument("--request-id")
    revoke.add_argument("--reason", default="explicit revoke")
    restore = sub.add_parser("restore", help="显式恢复末版知识；重核证据，不由候选重试自动恢复")
    restore.add_argument("knowledge_id")
    restore.add_argument("--expected-revision", type=int, required=True)
    restore.add_argument("--expected-generation", type=int)
    restore.add_argument("--request-id")
    restore.add_argument("--reason", default="explicit restore")
    restore.add_argument("--event-ref", action="append", default=[])
    actions = sub.add_parser("knowledge-actions", help="查看知识生命周期动作摘要")
    actions.add_argument("--knowledge-id")
    actions.add_argument("--limit", type=int, default=20)
    actions.add_argument("--offset", type=int, default=0)
    sub.add_parser("knowledge-action").add_argument("request_id")
    maturity = sub.add_parser("knowledge-maturity", help="查看成熟度与晋升所缺依据")
    maturity.add_argument("knowledge_id")
    maturity.add_argument("--expected-revision", type=int, required=True)
    promote = sub.add_parser("knowledge-promote", help="按确定性门槛晋升Stable；不调用模型")
    promote.add_argument("knowledge_id")
    promote.add_argument("--expected-revision", type=int, required=True)
    promote.add_argument("--request-id")
    promote.add_argument("--reason", default="explicit promotion")
    prepare = sub.add_parser("knowledge-release-prepare", help="准备当前知识的不可变发布清单")
    prepare.add_argument("--reason", default="")
    prepare.add_argument("--max-items", type=int, default=500)
    daily = sub.add_parser("knowledge-daily-release", help="有变化才准备并提交知识批次，不新增模型调用")
    daily.add_argument("--reason", default="Daily Release")
    daily.add_argument("--max-items", type=int, default=500)
    sub.add_parser("knowledge-release-commit", help="复查版本并原子提交清单").add_argument("release_id")
    releases = sub.add_parser("knowledge-releases", help="查看知识发布批次摘要")
    releases.add_argument("--limit", type=int, default=20)
    releases.add_argument("--offset", type=int, default=0)
    release = sub.add_parser("knowledge-release", help="按页读取发布清单")
    release.add_argument("release_id")
    release.add_argument("--limit", type=int, default=20)
    release.add_argument("--offset", type=int, default=0)
    rollback = sub.add_parser("knowledge-release-rollback", help="安全回退分发清单，不恢复已撤销知识")
    rollback.add_argument("release_id")
    rollback.add_argument("--expected-head", required=True)
    rollback.add_argument("--request-id")
    rollback.add_argument("--reason", default="explicit release rollback")
    sub.add_parser("doctor", help="按需检查存储和索引一致性，不更改知识")
    quality = sub.add_parser("quality-report", help="只读核对知识质量、展示、采用、复核优先级与阶段积压")
    quality.add_argument("--all-projects", action="store_true", help="按项目 ID 分页汇总当前数据目录")
    quality.add_argument("--after", help="从上一页 next_after 之后继续")
    quality.add_argument("--examples", type=int, default=5, help="每类最多列出的记录数，0–100，默认 5")
    quality.add_argument("--deep-work", action="store_true", help="每项目核对最多 20000 条工作历史来源，保留查询时限")
    commands = sub.add_parser("codex-command-report", help="只读核对 Codex 单轮原生命令退出码和 Hook 回执")
    commands.add_argument("--conversation", required=True, help="当前工作区的 Codex 原生对话 ID")
    commands.add_argument("--turn-id", required=True, help="只核对这一轮的命令")
    commands.add_argument("--codex-cli", required=True, help="本机受信 Codex 可执行文件的绝对路径")
    recovery = sub.add_parser("phase-recovery-plan", help="只读核对 Codex 跨对话派发未归属的交付回执")
    recovery.add_argument("--conversation", help="仅核对指定原生对话 ID")
    recovery.add_argument("--phase-id", help="仅核对一个阶段")
    repair = sub.add_parser("phase-recovery-apply", help="按单条预览补齐交付关联并封存，后续可能按原策略审核")
    repair.add_argument("--phase-id", required=True)
    repair.add_argument("--plan-id", required=True)
    repair.add_argument("--confirm", action="store_true")
    storage = sub.add_parser("storage-status", help="只读查看指定项目的 SQLite 占用和工具参数重复样本")
    storage.add_argument("--days", type=int, default=7, help="近期事件统计天数（1–90）")
    storage.add_argument("--tool-sample", type=int, default=800, help="最近工具结束事件抽样上限（0–2000，0为关闭）")
    refresh = sub.add_parser("storage-refresh", help="分批补齐共享数据库的派生存储计数")
    refresh.add_argument("--max-rows", type=int, default=25_000, help="本批最多处理事件数（1–100000）")
    refresh.add_argument("--confirm", action="store_true")
    clean_plan = sub.add_parser("storage-cleanup-plan", help="只读预览指定项目过期文件诊断记录的清理范围")
    clean_plan.add_argument("--retain-days", type=int, default=30, help="保留最近诊断的天数（1–3650）")
    clean_apply = sub.add_parser("storage-cleanup-apply", help="归档后清理明确批准的单批文件诊断记录")
    clean_apply.add_argument("archive", help="新诊断归档文件，默认 gzip，.xz 可选")
    clean_apply.add_argument("--retain-days", type=int, required=True, help="预览返回的 retain_days")
    clean_apply.add_argument("--cutoff", type=float, required=True, help="预览返回的 cutoff")
    clean_apply.add_argument("--plan-id", required=True, help="预览返回的 plan_id")
    clean_apply.add_argument("--confirm", action="store_true")
    clean_restore = sub.add_parser("storage-cleanup-restore", help="用已登记归档恢复文件诊断记录")
    clean_restore.add_argument("archive")
    clean_restore.add_argument("--confirm", action="store_true")
    project_export = sub.add_parser("storage-project-export", help="将指定项目导出为离线 SQLite 证据归档")
    project_export.add_argument("destination", help="新压缩归档文件，默认 gzip，.xz 可选")
    sub.add_parser("storage-project-verify", help="校验项目证据归档").add_argument("source")
    project_restore = sub.add_parser("storage-project-restore", help="将项目归档恢复到新的离线 SQLite 文件")
    project_restore.add_argument("source")
    project_restore.add_argument("destination")
    for command, description in (("storage-project-seal", "加密项目归档"),
                                 ("storage-project-upload", "加密项目归档并显式上传到私有存储")):
        seal = sub.add_parser(command, help=description)
        seal.add_argument("source")
        seal.add_argument("destination", help="新加密文件")
        seal.add_argument("--recipient", required=True, help="age 公钥")
        if command == "storage-project-upload":
            seal.add_argument("--confirm", action="store_true", help="使用 ALP_STORAGE_UPLOAD_URL 进行一次 HTTPS PUT")
    unseal = sub.add_parser("storage-project-unseal", help="解密并校验已取回的项目归档")
    unseal.add_argument("source")
    unseal.add_argument("destination")
    unseal.add_argument("--identity", required=True, help="本机 age 私钥文件")
    unpack = sub.add_parser("storage-backup-unpack", help="将压缩整库备份恢复到新的离线文件")
    unpack.add_argument("source")
    unpack.add_argument("destination")
    unpack.add_argument("--sha256", help="backup 返回的原始数据库 SHA-256")
    compact = sub.add_parser("storage-compact-copy", help="压紧经校验的整库离线副本并比对记录")
    compact.add_argument("source", help="storage-backup-unpack 恢复的离线副本")
    compact.add_argument("destination", help="新离线 .sqlite3 文件")
    compact.add_argument("--sha256", required=True, help="backup 返回的原始数据库 SHA-256")
    sub.add_parser("rebuild-index", help="从当前有效知识原子重建可派生索引")
    backup = sub.add_parser("backup", help="使用SQLite在线备份，目标必须不存在")
    backup.add_argument("destination")
    backup.add_argument("--compressed", action="store_true", help="以 .gz 或 .xz 保存经校验的整库备份")
    search = sub.add_parser("search")
    search.add_argument("query")
    search.add_argument("--filters", help="分类、知识用途、工具、版本、错误码、环境、验证方式的精确筛选JSON对象")
    sub.add_parser("read").add_argument("knowledge_id")
    work_search = sub.add_parser("work-search", help="检索本项目已观察的工作历史索引，不扫描文件或调用模型")
    work_search.add_argument("query", nargs="?", default="")
    work_search.add_argument("--file-path")
    work_search.add_argument("--limit", type=int, default=5)
    work_search.add_argument("--max-chars", type=int, default=3000)
    work_read = sub.add_parser("work-read", help="分页读取已保存的工作摘要或可见证据投影，不恢复截断原文")
    work_read.add_argument("memory_id")
    work_read.add_argument("--expected-revision", type=int)
    work_read.add_argument("--offset", type=int, default=0)
    work_read.add_argument("--max-chars", type=int, default=6000)
    work_read.add_argument("--section", choices=["summary", "evidence"], default="summary")
    work_rebuild = sub.add_parser("work-rebuild", help="显式为已有事件及工作摘要有界重建索引；不扫描项目或宿主对话，不调用模型")
    work_rebuild.add_argument("--cursor", help="沿用前页next_cursor")
    work_rebuild.add_argument("--limit", type=int, default=100)
    admin = sub.add_parser("admin-once")
    admin.add_argument("--problem")
    batch = sub.add_parser("admin-batch", help="按案例数、调用数与时长运行有限审核批次")
    batch.add_argument("--dispatch-token", help="由本地Hook预留的后台派发身份")
    drain = sub.add_parser("admin-drain", help="在有限运行时长内按待办连续执行小批审核；不处理历史批次")
    drain.add_argument("--dispatch-token")
    configure = sub.add_parser("admin-configure", help="明确开启或关闭当前项目/宿主的自动知识审核；不自动发布")
    configure.add_argument("--enabled", choices=["on", "off"], required=True)
    configure.add_argument("--provider", choices=["host", "codex", "antigravity", "dsh"], help="首次默认 host，后续省略保留")
    configure.add_argument("--model-mode", choices=["first", "current", "default", "fixed"], help="首次默认 first，后续省略保留")
    configure.add_argument("--model", help="fixed 模式的模型标识")
    command_options = configure.add_mutually_exclusive_group()
    command_options.add_argument("--command-file", help="可选 JSON 可执行参数数组，不包含令牌或模型选项")
    command_options.add_argument("--codex-http", action="store_true", help="当前项目显式使用ChatGPT登录的HTTP审核连接；模型和预算保持原策略")
    command_options.add_argument("--codex-host", action="store_true", help="改用标准 codex 审核命令，跟随当前宿主，解除旧版本路径固定")
    configure.add_argument("--expected-policy-version", type=int)
    admin_status = sub.add_parser("admin-status", help="检查当前项目/宿主审核设置与预算，不调用模型")
    admin_status.add_argument("--conversation", help="可选宿主原生会话ID，用于核对当前模型")
    retry = sub.add_parser("admin-retry", help="核对失败或未知调用后明确允许一次再审，原额度记录保留")
    retry.add_argument("call_id")
    retry.add_argument("--reason", required=True)
    ref_status = sub.add_parser("candidate-reference-status", help="只读查看候选参考策略，不调用模型")
    ref_configure = sub.add_parser("candidate-reference-configure", help="明确开启或关闭本项目候选参考，与发布策略独立")
    ref_configure.add_argument("enabled", choices=["on", "off"])
    ref_configure.add_argument("--expected-version", required=True, type=int)
    ref_configure.add_argument("--confirm", action="store_true")
    ref_history = sub.add_parser("candidate-reference-history", help="明确授权或撤回一个已冻结历史批次的候选参考")
    ref_history.add_argument("job_id")
    ref_history.add_argument("enabled", choices=["on", "off"])
    ref_history.add_argument("--expected-version", required=True, type=int)
    ref_history.add_argument("--confirm", action="store_true")
    ref_resolve = sub.add_parser("candidate-reference-resolve", help="明确核对候选疑问后恢复参考资格检查，不发布知识")
    ref_resolve.add_argument("candidate_id")
    ref_resolve.add_argument("--expected-version", required=True, help="审批详情中的疑问快照版本")
    ref_resolve.add_argument("--reason", required=True)
    ref_resolve.add_argument("--confirm", action="store_true")
    response_status = sub.add_parser("admin-response-status", help="查看管理员公开答复是否可本地重验，不调用模型")
    response_status.add_argument("call_id")
    recheck = sub.add_parser("admin-response-recheck", help="明确重新验收已保存公开答复，不重新调用模型或修改原用量")
    recheck.add_argument("call_id")
    recheck.add_argument("--request-id", required=True)
    recheck.add_argument("--expected-version", required=True, type=int)
    recheck.add_argument("--confirm", action="store_true")
    history_recheck = sub.add_parser("history-response-recheck", help="明确验收本次历史调用的冻结公开答复；不扫描、不续审、不调用模型")
    history_recheck.add_argument("call_id")
    history_recheck.add_argument("--request-id", required=True, help="同一次操作重试必须沿用相同ID与参数")
    history_recheck.add_argument("--expected-version", required=True, type=int)
    history_recheck.add_argument("--expected-job-version", required=True, help="admin-response-status 返回的完整冻结批次版本指纹")
    history_recheck.add_argument("--confirm", action="store_true", help="仅授权本次调用的冻结资料，本地验收保留原用量和重试锁")
    history_recheck.add_argument("--acknowledge-boundary", action="store_true", help="额外确认暂停、取消、暂存、中断或账户／治理边界变化")
    history_recheck.add_argument("--reason", required=True, help="明确说明本次恢复或访问确认的原因")
    history_recheck.add_argument("--allow-publication", action="store_true", help="额外允许在原批授权与当前策略共同范围内发布；默认只保存候选")
    reviews = sub.add_parser("reviews", help="查看持久审核原因、缺证需求与候选引用")
    reviews.add_argument("--problem")
    reviews.add_argument("--limit", type=int, default=20)
    governance = sub.add_parser("governance-propose", help="从JSON文件提交治理提议，不执行")
    governance.add_argument("file")
    execute = sub.add_parser("governance-execute", help="受信入口校验并执行治理提议，保存幂等回执")
    execute.add_argument("proposal_id")
    sync = sub.add_parser("sync")
    sync.add_argument("--retry", help="先人工核对远端结果，再显式重试此知识操作ID")
    sync.add_argument("--backfill", action="store_true", help="先将现有正式知识加入同步队列，再同步一项")
    sync_list = sub.add_parser("sync-list", help="查看分发队列的安全摘要")
    sync_list.add_argument("--state")
    sync_list.add_argument("--limit", type=int, default=20)
    sync_list.add_argument("--offset", type=int, default=0)
    sub.add_parser("sync-read", help="查看单条分发的诊断与回执").add_argument("operation_id")
    sync_batch = sub.add_parser("sync-batch", help="有界处理pending分发，blocked仍待对账")
    sync_batch.add_argument("--max-items", type=int, default=20)
    sync_batch.add_argument("--max-seconds", type=float, default=30)
    export = sub.add_parser("install")
    export.add_argument("--host", choices=["codex", "antigravity", "dsh"], default=argparse.SUPPRESS)
    export.add_argument("destination")
    export.add_argument("--runtime-store", help="版本化稳定运行目录，不随插件缓存清理")
    export.add_argument("--hook-mode", choices=["observe", "enforce"], help="可信Hook故障策略；省略按配置")
    export.add_argument("--upgrade", action="store_true", help="验证并覆盖已有插件导出；保留旧目录备份")
    export.add_argument("--defer-if-active", action="store_true",
                        help="升级切换前只读检查近期宿主活动，未结束或无法核实时保留旧安装并返回退出码 3")
    export.add_argument("--expected-release-id", help="覆盖时校验旧安装的固定运行版本身份")
    export.add_argument("--python", help="独立Python 3.10+的绝对路径；省略时首次安装用当前解释器，升级沿用原解释器")
    export.add_argument("--allow-volatile-python", action="store_true", help="明确接受缓存或临时解释器被清理后失效的风险")
    health = sub.add_parser("installation-check", help="只读检查安装与Python，不打开知识库或调用模型")
    health.add_argument("--installation", required=True)
    backups = sub.add_parser("installation-backups", help="预览升级备份、外置目录和保留建议；不删除文件")
    backups.add_argument("--installation", required=True)
    backups.add_argument("--keep", type=int, default=2, help="建议保留最近多少个可恢复发布版本，默认2")
    backups.add_argument("--limit", type=int, default=128, help="每批最多核验的备份数，1～256，默认128")
    relocate = sub.add_parser("relocate-installation-backups", help="将已核验旧备份可逆迁出插件目录，不删除内容")
    relocate.add_argument("--installation", required=True)
    relocate.add_argument("--keep", type=int, default=2)
    relocate.add_argument("--limit", type=int, default=128)
    relocate.add_argument("--plan-id", required=True, help="installation-backups 返回的当前准确计划身份")
    relocate.add_argument("--confirm", action="store_true")
    repair = sub.add_parser("repair-python", help="保留固定版本、项目、知识与配置，原子重绑已验证安装的Python")
    repair.add_argument("--installation", required=True)
    repair.add_argument("--python", help="替换解释器的绝对路径；省略使用当前解释器")
    repair.add_argument("--expected-release-id")
    repair.add_argument("--allow-volatile-python", action="store_true")
    repair.add_argument("--confirm", action="store_true", help="明确执行安装启动文件替换；自动保留旧目录备份")
    ui = sub.add_parser("install-ui", help="导出Antigravity全局纯UI桥并登记明确项目安装；不启用管理员或修改宿主设置")
    ui.add_argument("destination", help="全局纯UI目录，建议 ~/.gemini/config/plugins/agent-learning-ui")
    ui.add_argument("--installation", action="append", required=True, help="明确的项目级Antigravity插件导出目录；可重复")
    ui.add_argument("--upgrade", action="store_true", help="验证并更新已有纯UI桥，保留其他项目及旧目录备份")
    ui.add_argument("--remove", action="store_true", help="仅移除选中安装的UI登记；不卸载项目核心")
    native_hook = sub.add_parser("antigravity-hook", help="接收固定安装工作区的Antigravity原生事件")
    native_hook.add_argument("--event", required=True, choices=["PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop"])
    native_hook.add_argument("--hook-mode", choices=["observe", "enforce"])
    reset = sub.add_parser("antigravity-session-reset", help="受信入口重置无法辨别的原生轨迹；暂停任务并失效旧句柄与许可")
    reset.add_argument("--conversation", required=True, help="原生conversationId，不含宿主前缀")
    dsh_hook = sub.add_parser("dsh-hook", help="接收DSH原生事件")
    dsh_hook.add_argument("--event", required=True, choices=[
        "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
        "Stop", "Interrupt", "SubagentStart", "SubagentStop",
    ])
    dsh_hook.add_argument("--hook-mode", choices=["observe", "enforce"])
    dsh_reset = sub.add_parser("dsh-session-reset", help="受信入口重置指定DSH会话轨迹；暂停任务并失效旧句柄与许可")
    dsh_reset.add_argument("--conversation", required=True, help="原生DSH sessionId，不含宿主前缀")
    return p


def _storage_report_or_maintenance(args):
    command = args.command
    workspace_commands = {"storage-status", "storage-cleanup-plan", "storage-cleanup-apply",
                          "storage-cleanup-restore", "storage-project-export"}
    if command in workspace_commands and (not args.workspace or not Path(args.workspace).is_absolute()):
        raise ContractError(f"{command} requires an explicit absolute --workspace")
    host = {"host": args.host, "host_instance": args.host_instance}
    if command == "storage-refresh":
        from .storage_counters import refresh_storage_counters
        return refresh_storage_counters(args.home, max_rows=args.max_rows, confirm=args.confirm, **host)
    if command in {"storage-status", "storage-cleanup-plan"}:
        from .storage_inspection import inspect_storage
        if command == "storage-status":
            return inspect_storage(args.home, args.workspace, days=args.days, tool_sample=args.tool_sample, **host)
        return inspect_storage(args.home, args.workspace, cleanup_days=args.retain_days, tool_sample=0, **host)
    if command in {"storage-cleanup-apply", "storage-cleanup-restore"}:
        from .storage_cleanup_apply import cleanup_diagnostics, restore_diagnostics
        if command == "storage-cleanup-apply":
            return cleanup_diagnostics(args.home, args.workspace, args.archive, retain_days=args.retain_days,
                cutoff=args.cutoff, expected_plan_id=args.plan_id, confirm=args.confirm, **host)
        return restore_diagnostics(args.home, args.workspace, args.archive, confirm=args.confirm, **host)
    if command == "backup" or command == "storage-backup-unpack":
        from .storage_snapshot import backup_compressed, unpack_compressed_backup
        if command == "backup":
            return backup_compressed(args.home, args.destination, **host)
        return unpack_compressed_backup(args.source, args.destination, expected_sha256=args.sha256)
    if command == "storage-compact-copy":
        from .storage_compaction import compact_snapshot_copy
        return compact_snapshot_copy(args.source, args.destination, expected_sha256=args.sha256)

    from .storage_project_archive import export_project_archive, restore_project_archive, verify_project_archive
    if command == "storage-project-export":
        return export_project_archive(args.home, args.workspace, args.destination, **host)
    if command == "storage-project-restore":
        return restore_project_archive(args.source, args.destination)
    if command == "storage-project-verify":
        return verify_project_archive(args.source)

    from .storage_cloud import seal_archive, unseal_archive, upload_archive, validate_upload_url
    if command == "storage-project-unseal":
        return unseal_archive(args.source, args.destination, args.identity, verify=verify_project_archive)
    verified = {}

    def verify_source(path):
        verified.update(verify_project_archive(path, require_private_projection=True))

    if command == "storage-project-seal":
        return seal_archive(args.source, args.destination, args.recipient, verify=verify_source)
    if command != "storage-project-upload":
        raise ContractError("unsupported storage command")
    if not args.confirm:
        raise ContractError("storage-project-upload requires --confirm")
    url = os.environ.get("ALP_STORAGE_UPLOAD_URL")
    if not url:
        raise ContractError("ALP_STORAGE_UPLOAD_URL must contain the authorized HTTPS upload URL")
    validate_upload_url(url)
    sealed = seal_archive(args.source, args.destination, args.recipient, verify=verify_source)
    uploaded = upload_archive(args.destination, url, confirm=True, expected_sha256=sealed["sha256"])
    return {**uploaded, "sealed_path": sealed.get("path", args.destination), "project_id": verified["project_id"]}


def main(argv=None):
    # console入口也输出UTF-8 JSON，不依赖源码脚本的初始化。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parser().parse_args(argv)
    if args.command in {"installation-backups", "relocate-installation-backups"}:
        try:
            from .installation_backups import backup_preview, migrate_backups
            if args.command == "installation-backups":
                result = backup_preview(args.installation, keep=args.keep, limit=args.limit)
            else:
                result = migrate_backups(args.installation, keep=args.keep, limit=args.limit,
                    expected_plan_id=args.plan_id, confirm=args.confirm)
            print(encode(result))
            return 0
        except (ContractError, OSError) as exc:
            print(encode({"status": "error", "reason": str(exc)}), file=sys.stderr)
            return 1
    if args.command in {"installation-check", "repair-python"}:
        try:
            if args.command == "installation-check":
                from .installation_health import installation_check
                result = installation_check(args.installation)
            else:
                if not args.confirm:
                    raise ContractError("repair-python requires --confirm; use installation-check for read-only diagnostics")
                from .installation_repair import repair_python
                result = repair_python(args.installation, args.python, expected_release_id=args.expected_release_id,
                                       allow_volatile_python=args.allow_volatile_python)
            print(encode(result))
            return 1 if result["status"] == "repair_needed" else 0
        except (ContractError, OSError) as exc:
            print(encode({"status": "error", "reason": str(exc)}), file=sys.stderr)
            return 1
    if args.command in {"codex-action", "codex-panel", "codex-connect", "codex-upgrade-check"}:
        try:
            if args.host != "codex":
                raise ContractError("Codex visual controls require --host codex")
            if args.host_instance != "default" and (args.command == "codex-upgrade-check"
                                                     or (args.command == "codex-connect" and args.rolling_from)):
                raise ContractError("Codex rollout and upgrade checks require the default host instance")
            if args.command == "codex-upgrade-check":
                from .install_update import safe_path
                from .upgrade_activity import codex_upgrade_check
                home = args.home if args.home is not None else os.environ.get("ALP_HOME")
                if not home or not Path(home).is_absolute():
                    raise ContractError("Codex upgrade check requires absolute --home or ALP_HOME")
                result = codex_upgrade_check(safe_path(home))
                print(encode(result))
                return 3 if result["status"] == "deferred" else 0
            if args.command == "codex-connect":
                from .codex_connect import connect
                result = connect(args.installation, workspace=args.workspace, home=args.home, config=args.config,
                    codex_home=args.codex_home, check=args.check, repair_python=args.repair_python,
                    all_worktrees=args.all_worktrees, consolidate_worktrees=args.consolidate_worktrees,
                    rolling_from=args.rolling_from, keep_project_launcher=args.keep_project_launcher,
                    finish_rollout=args.finish_rollout, offline_rollout=args.offline_rollout)
                print(encode(result))
                if result["status"] == "deferred":
                    return 3
                return 1 if result["status"] == "partial" else 0
            elif args.command == "codex-action":
                from .codex_actions import install_action
                print(encode(install_action(args.installation, workspace=args.workspace, home=args.home,
                    config=args.config, host_instance=args.host_instance, remove=args.remove)))
            else:
                from .codex_panel import open_panel
                open_panel(args.installation, workspace=args.workspace, home=args.home,
                           host_instance=args.host_instance, port=args.port, open_browser=not args.no_open)
            return 0
        except (ContractError, OSError) as exc:
            print(encode({"status": "error", "reason": str(exc)}), file=sys.stderr)
            return 1
    if args.command == "install-ui":
        try:
            from .ui_install import install_ui
            print(encode(install_ui(args.destination, args.installation, upgrade=args.upgrade, remove=args.remove)))
            return 0
        except (ContractError, OSError) as exc:
            print(encode({"status": "error", "reason": str(exc)}), file=sys.stderr)
            return 1
    if args.command == "install":
        try:
            if args.host_instance != "default":
                raise ContractError("installation exports currently require host_instance=default")
            binding = ({"panel_workspace": args.workspace} if args.host == "codex"
                       else {"workspace": args.workspace})
            if args.host != "codex" or args.defer_if_active:
                binding["home"] = args.home
            if args.defer_if_active:
                binding["defer_if_active"] = True
            result = install(args.destination, runtime_store=args.runtime_store, hook_mode=args.hook_mode,
                             upgrade=args.upgrade, expected_release_id=args.expected_release_id,
                             python=args.python, allow_volatile_python=args.allow_volatile_python,
                             host=args.host, **binding)
            print(encode(result))
            return 3 if result.get("status") == "deferred" else 0
        except (ContractError, OSError) as exc:
            print(encode({"status": "error", "reason": str(exc)}), file=sys.stderr)
            return 1
    runtime = None
    project_installation = None
    try:
        if args.command == "codex-command-report":
            from .codex_command_report import command_report
            if args.host != "codex" or args.host_instance != "default":
                raise ContractError("codex-command-report requires the default Codex host")
            result = command_report(args.home, args.workspace, args.conversation, args.turn_id, args.codex_cli)
            print(encode(result))
            return 0
        if args.command == "quality-report":
            from .quality_inspection import inspect_quality
            result = inspect_quality(args.home, args.workspace, all_projects=args.all_projects, deep_work=args.deep_work,
                                     after=args.after, examples=args.examples, host=args.host, host_instance=args.host_instance)
            print(encode(result))
            return 0
        if args.command in {"phase-recovery-plan", "phase-recovery-apply"}:
            from .phase_repair import repair_command
            print(encode(repair_command(args)))
            return 0
        if args.command == "serve":
            if args.inherit_worktrees and (not args.panel_discovery or args.workspace is not None
                                           or args.home is not None or args.host_instance != "default"):
                raise ContractError("worktree inheritance requires host discovery and the process working directory")
            if args.panel_discovery:
                if (args.host != "codex" or args.role != "worker" or args.panel_installation
                        or args.plugin_installation or args.context_handle):
                    raise ContractError("panel discovery requires an unbound Codex worker connection")
                if args.inherit_worktrees:
                    from .codex_inheritance import inherited_binding
                    project_installation = inherited_binding(Path.cwd())
                if not project_installation:
                    Server(None, None, panel_discovery=True).serve()
                    return 0
                args.workspace = project_installation["checkout"]
                args.panel_installation = project_installation["installation"]
                args.panel_discovery = False
            installation = args.plugin_installation or args.panel_installation
            if installation and not project_installation:
                if args.host != "codex" or args.role != "worker":
                    raise ContractError("project panel connections require a Codex worker")
                if (args.plugin_installation and args.panel_installation
                        and Path(args.plugin_installation).resolve() != Path(args.panel_installation).resolve()):
                    raise ContractError("project and panel installation must match")
                from .project_admission import require_project_installation
                from .release import RELEASE_DIRECTORY
                source = Path(__file__).resolve().parent.parent
                fixed_runtime = source if (source / "release.json").is_file() or RELEASE_DIRECTORY.fullmatch(source.name) else None
                project_installation = require_project_installation(args.workspace or str(Path.cwd()), installation,
                                                                     host=args.host, runtime_directory=fixed_runtime)
            if project_installation and "rollout" in project_installation:
                from .codex_rollout import verify_environment
                verify_environment(project_installation, args.home)
        if args.command == "panel-serve":
            from .panel_control import serve_panel
            if hasattr(sys.stdin, "reconfigure"):
                sys.stdin.reconfigure(encoding="utf-8")
            serve_panel(args.installation)
            return 0
        if args.command in {"admin-configure", "work-rebuild"} and not args.workspace:
            raise ContractError(f"{args.command} requires an explicit --workspace")
        if args.command == "event-invalidate":
            if not args.confirm or not args.workspace or not Path(args.workspace).is_absolute():
                raise ContractError("event invalidation requires --confirm and an absolute --workspace")
            from .runtime import assert_correctable_event, normalize_event_correction
            from .runtime_storage import STORAGE_SCHEMA
            from .workspace_links import open_workspace_link_view, workspace_project
            with open_workspace_link_view(args.home, host=args.host, host_instance=args.host_instance) as view:
                if view.db.execute("PRAGMA user_version").fetchone()[0] != STORAGE_SCHEMA:
                    raise ContractError("event correction requires an explicitly upgraded project database")
                project = workspace_project(view, args.workspace)
                normalize_event_correction(args.event_id, args.reason, args.expected_capture_digest)
                event = view.db.execute("SELECT type,capture_digest FROM events WHERE project=? AND id=?",
                                        (project, args.event_id)).fetchone()
                assert_correctable_event(event, args.expected_capture_digest)
            with closing(Runtime(args.home, host=args.host, host_instance=args.host_instance)) as runtime:
                if workspace_project(runtime, args.workspace) != project:
                    raise ContractError("workspace project changed; refresh the event before invalidating it")
                result = runtime.invalidate_event(project, args.event_id, args.reason,
                                                  expected_capture_digest=args.expected_capture_digest)
            print(encode(result))
            return 0
        if args.command.startswith("history-"):
            if not args.workspace:
                raise ContractError("history commands require an explicit --workspace; installation cwd is not a project choice")
            if args.command in {"history-prepare", "history-run", "history-defer"} and not args.confirm:
                raise ContractError("history reading and processing require explicit user selection (--confirm)")
        if args.command in {"workspace-list", "workspace-link", "workspace-unlink"}:
            if not args.workspace or not Path(args.workspace).is_absolute():
                raise ContractError("workspace commands require an explicit absolute --workspace")
            if args.command != "workspace-list" and not args.confirm:
                raise ContractError("workspace link changes require --confirm")
        if args.command.startswith("storage-") or (args.command == "backup" and args.compressed):
            result = _storage_report_or_maintenance(args)
            print(encode(result))
            return 1 if result["status"] in {"not_uploaded", "unknown"} else 0
        args.workspace = args.workspace or str(Path.cwd())
        if args.command in {"update-check", "update-status", "update-notice", "update-choice"}:
            from .software_updates import (load_config, check_updates, update_status,
                                           notification_status, update_notice_choice)
            default_home = (Path(os.environ["LOCALAPPDATA"]) / "AgentLearning"
                            if os.environ.get("LOCALAPPDATA") else Path.home() / ".local/share/agent-learning")
            home = Path(args.home or os.environ.get("ALP_HOME") or default_home).resolve()
            settings = load_config(home)
            if args.command == "update-status":
                result = update_status(home, settings)
            elif args.command == "update-notice":
                result = notification_status(home, settings)
            elif args.command == "update-choice":
                result = update_notice_choice(home, settings, args.choice, args.version,
                                              snooze_seconds=args.snooze_seconds)
            else:
                result = check_updates(home, settings, force=args.force, reservation=args.reservation)
            print(encode(result))
            return 0
        if args.command.startswith("evaluation-"):
            from .task_evaluation import write_protocol, run_protocol, report_files
            if args.command == "evaluation-protocol":
                result = write_protocol(args.spec, args.output)
            elif args.command == "evaluation-run":
                result = run_protocol(args.protocol, args.adapter, args.output,
                                      timeout_seconds=args.timeout_seconds)
            else:
                result = report_files(args.protocol, args.records, args.output)
            print(encode(result))
            return 0
        if args.command == "browser":
            from .knowledge_browser import make_browser_server, resolve_browser_project
            default_home = (Path(os.environ["LOCALAPPDATA"]) / "AgentLearning"
                            if os.environ.get("LOCALAPPDATA") else Path.home() / ".local/share/agent-learning")
            home = Path(args.home or os.environ.get("ALP_HOME") or default_home).resolve()
            database = home / "runtime.sqlite3"
            workspace = args.workspace
            if args.host == "codex" and workspace and not args.project_id:
                from .project_admission import codex_project_binding
                binding = codex_project_binding(workspace)
                if binding:
                    workspace = binding["workspace"]
            project = resolve_browser_project(database, workspace, args.project_id)
            browser_server = make_browser_server(database, project, port=args.port,
                review=args.review, admin_control=args.admin_control, language=args.language, runtime_host=args.host,
                runtime_instance=args.host_instance)
            try:
                connection = {"status": "serving", "project": project, "url": browser_server.url,
                              "access_token": browser_server.access_token,
                              "read_only": not (args.review or args.admin_control), "language": args.language, "stop": "Ctrl+C"}
                if args.admin_control:
                    connection.update(admin_token=browser_server.admin_token, admin_control_url=browser_server.browser_url)
                if args.review:
                    connection.update(review_token=browser_server.review_token,
                                      review_url=browser_server.browser_url)
                print(encode(connection), flush=True)
                if args.open:
                    import webbrowser
                    webbrowser.open(browser_server.browser_url)
                try:
                    browser_server.serve_forever(poll_interval=0.25)
                except KeyboardInterrupt:
                    pass
            finally:
                browser_server.server_close()
            return 0
        if args.command in {"antigravity-hook", "antigravity-session-reset"}:
            args.host = "antigravity"
        if args.command in {"dsh-hook", "dsh-session-reset"}:
            args.host = "dsh"
        if args.command in {"workspace-list", "workspace-link", "workspace-unlink"}:
            from .workspace_links import (open_workspace_link_view, workspace_project,
                                          workspace_links_status, set_workspace_link)
            with open_workspace_link_view(args.home, host=args.host, host_instance=args.host_instance) as view:
                project = workspace_project(view, args.workspace)
                if args.project is not None and args.project != project:
                    raise ContractError("workspace project identity does not match the current project")
                if args.command == "workspace-list":
                    result = {"project": project, "project_id": project,
                              **workspace_links_status(view, project, args.workspace)}
                else:
                    result = set_workspace_link(view, project, args.workspace, args.root,
                        expected_version=args.expected_version, confirm=args.confirm,
                        remove=args.command == "workspace-unlink")
            print(encode(result))
            return 0
        runtime = Runtime(args.home, host=args.host, host_instance=args.host_instance)
        if args.command == "antigravity-session-reset":
            from .antigravity import reset_session
            print(encode(reset_session(runtime, args.workspace, args.conversation)))
            return 0
        if args.command == "antigravity-hook":
            from .antigravity import AntigravityAdapter
            data = sys.stdin.buffer.read(Server.MAX_MESSAGE_BYTES + 1)
            if len(data) > Server.MAX_MESSAGE_BYTES:
                raise ContractError("hook input exceeds byte limit")
            print(encode(AntigravityAdapter(runtime, args.workspace, args.hook_mode).handle(
                args.event, json.loads(data.decode("utf-8-sig")))))
            return 0
        if args.command == "dsh-session-reset":
            from .dsh import reset_session as reset_dsh_session
            print(encode(reset_dsh_session(runtime, args.workspace, args.conversation)))
            return 0
        if args.command == "dsh-hook":
            from .dsh import DshAdapter
            data = sys.stdin.buffer.read(Server.MAX_MESSAGE_BYTES + 1)
            if len(data) > Server.MAX_MESSAGE_BYTES:
                raise ContractError("hook input exceeds byte limit")
            print(encode(DshAdapter(runtime, args.workspace, args.hook_mode).handle(
                args.event, json.loads(data.decode("utf-8-sig")))))
            return 0
        if getattr(args, "conversation", None) is not None:
            args.conversation = runtime.host_conversation(args.conversation)
        if args.command == "account-changed":
            print(encode(runtime.account_changed(notification_id=args.notification_id)))
            return 0
        if args.command in {"doctor", "rebuild-index", "backup"}:
            result = (runtime.doctor() if args.command == "doctor" else runtime.rebuild_index()
                      if args.command == "rebuild-index" else runtime.backup(args.destination))
            print(encode(result))
            return 0
        project_workspace = args.workspace
        if project_installation:
            if "checkout" in project_installation:
                project_workspace = project_installation["workspace"]
            else:
                runtime.project(project_installation["workspace"])
        project = runtime.project(project_workspace)
        if args.command == "serve":
            handle = args.context_handle
            if handle is None and args.host == "codex" and not args.inherit_worktrees:
                handle = os.environ.get("ALP_CONTEXT_HANDLE")
            Server(runtime, project, args.role, context_handle=handle, workspace=args.workspace,
                   panel_installation=args.panel_installation, panel_discovery=args.panel_discovery,
                   plugin_installation=args.plugin_installation,
                   inherited=project_installation if args.inherit_worktrees else None).serve()
            return 0
        if args.command == "status": result = runtime.status(project)
        elif args.command == "history-prepare":
            options = json.loads(Path(args.scan_options).read_text(encoding="utf-8-sig")) if args.scan_options else None
            sources = ([{"path": str(Path(path).absolute()), "kind": "conversation"} for path in args.conversation_file]
                       + [{"path": str(Path(path).absolute()), "kind": "artifacts"} for path in args.artifact_dir])
            result = runtime.history_prepare(project, args.workspace, extra_sources=sources or None, scan_options=options, mode=args.mode)
        elif args.command == "history-run": result = runtime.history_run(
            project, args.job_id, allow_review=args.allow_review, max_calls=args.max_calls, max_seconds=args.max_seconds,
            auto_reference=args.auto_reference)
        elif args.command == "history-status": result = runtime.history_status(project, args.job_id)
        elif args.command == "history-review-worker":
            from .history_review_control import run_history_review
            result = run_history_review(runtime, project, args.request_id)
        elif args.command == "history-jobs": result = runtime.history_jobs(project)
        elif args.command == "history-sources": result = runtime.history_source_report(
            project, args.job_id, section=args.section, offset=args.offset, limit=args.limit)
        elif args.command == "history-cases": result = runtime.history_cases(
            project, args.job_id, offset=args.offset, limit=args.limit)
        elif args.command == "history-cancel": result = runtime.history_cancel(project, args.job_id)
        elif args.command == "history-pause": result = runtime.history_pause(project, args.job_id)
        elif args.command == "history-defer": result = runtime.history_defer(project, args.job_id, args.reason)
        elif args.command == "history-skip": result = runtime.history_skip(project)
        elif args.command == "semantic-status": result = runtime.semantic_status(project)
        elif args.command == "semantic-refresh": result = runtime.semantic_refresh(project, limit=args.limit, rebuild=args.rebuild)
        elif args.command == "learning-effects": result = runtime.learning_effects(project, days=args.days)
        elif args.command == "knowledge-use": result = runtime.knowledge_use(
            project, args.context_handle, args.knowledge_id, args.knowledge_revision,
            args.expected_task_id, args.expected_task_revision, args.expected_write_version,
            operation_id=args.operation_id, idempotency_key=args.idempotency_key)
        elif args.command == "scheduler-status": result = runtime.scheduler_status(None if args.all else project)
        elif args.command == "scheduler-tick": result = runtime.scheduler_tick(
            None if args.all else project, max_jobs=args.max_jobs, max_seconds=args.max_seconds)
        elif args.command == "scheduler-run": result = runtime.scheduler_run(
            None if args.all else project, max_seconds=args.max_seconds, worker_token=args.worker_token,
            _wake_project=project if args.check_wake is not None else None, _wake_epoch=args.check_wake)
        elif args.command == "session-bind": result = runtime.register_context(project, args.conversation, agent_id=args.agent_id)
        elif args.command == "task": result = runtime.task_update(project, args.conversation, args.goal,
                                                json.loads(args.scope) if args.scope is not None else None,
                                                args.expected_revision, args.status, args.new_task,
                                                expected_task_id=args.expected_task_id,
                                                expected_write_version=args.expected_write_version, resume=args.resume)
        elif args.command == "execution-approve": result = runtime.approve_execution(
            project, args.conversation, args.expected_task_id, args.expected_write_version,
            json.loads(Path(args.rules).read_text(encoding="utf-8-sig")), workspace=str(Path(args.workspace).resolve()))
        elif args.command == "feedback": result = runtime.feedback(project, args.conversation, args.summary,
                                                args.category, args.event_ref, args.resolution, args.knowledge_id,
                                                expected_task_id=args.expected_task_id,
                                                expected_task_revision=args.expected_task_revision,
                                                knowledge_revision=args.knowledge_revision,
                                                feedback_kind=args.feedback_kind, idempotency_key=args.idempotency_key)
        elif args.command == "problems": result = runtime.problems(project)
        elif args.command == "packet": result = runtime.review_packet(project, args.problem_id,
                                                offset=args.offset, expected_revision=args.expected_revision,
                                                max_chars=args.max_chars, section=args.section)
        elif args.command == "propose": result = runtime.submit_candidate(project, **json.loads(Path(args.file).read_text(encoding="utf-8-sig")))
        elif args.command == "publish": result = runtime.publish(project, args.candidate_id,
                                                expected_generation=args.expected_generation,
                                                knowledge_id=args.knowledge_id, expected_revision=args.expected_revision)
        elif args.command == "revoke": result = runtime.revoke(project, args.knowledge_id,
                                                expected_revision=args.expected_revision,
                                                expected_generation=args.expected_generation,
                                                request_id=args.request_id, reason=args.reason)
        elif args.command == "restore": result = runtime.restore(project, args.knowledge_id,
                                                args.expected_revision, args.expected_generation,
                                                request_id=args.request_id, reason=args.reason, evidence_refs=args.event_ref)
        elif args.command == "knowledge-actions": result = runtime.knowledge_actions(project, args.knowledge_id, args.limit, args.offset)
        elif args.command == "knowledge-action": result = runtime.knowledge_action(project, args.request_id)
        elif args.command == "knowledge-maturity": result = runtime.knowledge_maturity(project, args.knowledge_id, args.expected_revision)
        elif args.command == "knowledge-promote": result = runtime.promote_knowledge(project, args.knowledge_id,
                                                args.expected_revision, request_id=args.request_id, reason=args.reason)
        elif args.command == "knowledge-release-prepare": result = runtime.prepare_knowledge_release(project,
                                                reason=args.reason, max_items=args.max_items)
        elif args.command == "knowledge-daily-release": result = runtime.daily_knowledge_release(project,
                                                reason=args.reason, max_items=args.max_items)
        elif args.command == "knowledge-release-commit": result = runtime.commit_knowledge_release(project, args.release_id)
        elif args.command == "knowledge-releases": result = runtime.list_knowledge_releases(project, limit=args.limit, offset=args.offset)
        elif args.command == "knowledge-release": result = runtime.read_knowledge_release(project, args.release_id,
                                                limit=args.limit, offset=args.offset)
        elif args.command == "knowledge-release-rollback": result = runtime.rollback_knowledge_release(project, args.release_id,
                                                expected_head=args.expected_head, request_id=args.request_id, reason=args.reason)
        elif args.command == "search": result = runtime.search(project, args.query,
                                                filters=json.loads(args.filters) if args.filters is not None else None)
        elif args.command == "read": result = runtime.read(project, args.knowledge_id)
        elif args.command == "work-search": result = runtime.work_search(
            project, args.query, file_path=args.file_path, workspace=args.workspace,
            limit=args.limit, max_chars=args.max_chars)
        elif args.command == "work-read":
            if args.offset and args.expected_revision is None:
                raise ContractError("expected_revision is required to continue a section page")
            result = runtime.work_read(project, args.memory_id, expected_revision=args.expected_revision,
                                       offset=args.offset, max_chars=args.max_chars, section=args.section)
        elif args.command == "work-rebuild": result = runtime.work_rebuild(
            project, args.workspace, cursor=args.cursor, limit=args.limit)
        elif args.command == "admin-once": result = admin_once(runtime, project, args.problem)
        elif args.command == "admin-batch": result = admin_batch(runtime, project, dispatch_token=args.dispatch_token)
        elif args.command == "admin-drain": result = admin_drain(runtime, project, dispatch_token=args.dispatch_token)
        elif args.command == "admin-configure":
            command = json.loads(Path(args.command_file).read_text(encoding="utf-8-sig")) if args.command_file else None
            policy = runtime.admin_policy(project)
            # Launcher repair also preserves legacy routing before the first
            # explicit project policy. Normal first-time setup still uses first.
            preserve_route = bool(policy["policy_version"]) or args.codex_host
            provider = args.provider or (policy["provider"] if preserve_route else "host")
            if args.codex_http or args.codex_host:
                if (runtime.host if provider == "host" else provider) != "codex":
                    flag = "--codex-http" if args.codex_http else "--codex-host"
                    raise ContractError(f"{flag} requires a Codex administrator provider")
                from .admin_providers import codex_http_command
                command = codex_http_command() if args.codex_http else ["codex"]
            mode = args.model_mode or (policy["model_mode"] if preserve_route else "first")
            model = args.model if args.model is not None else policy["model"] if mode == policy["model_mode"] else ""
            result = runtime.admin_configure(project, args.enabled == "on", provider, mode, model, command,
                                             expected_policy_version=(args.expected_policy_version if args.expected_policy_version is not None
                                                                      else policy["policy_version"]))
            # A prior visual pause is an independent admission switch. Explicit
            # CLI on/off controls that switch too, without resetting usage.
            from .admin_control import control_state
            with runtime.transaction():
                state = control_state(runtime, project)
                if bool(state["enabled"]) != (args.enabled == "on"):
                    runtime.db.execute("INSERT INTO admin_control_state(project,host_scope,enabled,version,updated) VALUES(?,?,?,?,?) ON CONFLICT(project,host_scope) DO UPDATE SET "
                        "enabled=excluded.enabled,version=excluded.version,updated=excluded.updated",
                        (project, runtime._session_scope(), int(args.enabled == "on"), state["version"] + 1, time.time()))
        elif args.command == "admin-status":
            from .admin_usage import admin_admission_status
            from .phase_review import status as phase_status
            admission = admin_admission_status(runtime, project)
            result = {**runtime.admin_routing_status(project, args.conversation), "budget": admission["global_usage"],
                      "project_usage": admission["project_usage"], "global_usage": admission["global_usage"],
                      "project_budget_policy": admission["project_usage"]["budget_policy"],
                      "global_budget_policy": admission["global_usage"]["budget_policy"], "admission": admission,
                      "phase_review": phase_status(runtime, project)}
        elif args.command == "admin-retry":
            from .admin_lifecycle import retry_call
            result = retry_call(runtime, project, args.call_id, args.reason)
        elif args.command == "candidate-reference-status":
            from .candidate_references import policy
            result = policy(runtime, project)
        elif args.command in {"candidate-reference-configure", "candidate-reference-history"}:
            from .candidate_references import configure, grant_history
            if not args.confirm:
                raise ContractError("candidate reference changes require --confirm")
            if args.command == "candidate-reference-configure":
                result = configure(runtime, project, args.enabled == "on", args.expected_version)
            else:
                result = grant_history(runtime, project, args.job_id, args.enabled == "on", args.expected_version)
        elif args.command == "admin-response-status":
            from .admin_response_store import status
            result = status(runtime, project, args.call_id)
        elif args.command == "candidate-reference-resolve":
            from .candidate_references import resolve_feedback
            if not args.confirm:
                raise ContractError("candidate concern resolution requires --confirm")
            result = resolve_feedback(runtime, project, args.candidate_id, args.expected_version, args.reason)
        elif args.command == "admin-response-recheck":
            from .admin_response_store import recheck
            result = recheck(runtime, project, args.call_id, request_id=args.request_id,
                expected_version=args.expected_version, expected_session_epoch=runtime.session_epoch(),
                expected_governance_epoch=runtime.host_epoch(), confirmed=args.confirm)
        elif args.command == "history-response-recheck":
            from .history_response_recovery import recheck
            result = recheck(runtime, project, args.call_id, request_id=args.request_id,
                expected_version=args.expected_version, expected_job_version=args.expected_job_version,
                expected_session_epoch=runtime.session_epoch(), expected_governance_epoch=runtime.host_epoch(),
                acknowledge_boundary=args.acknowledge_boundary, reason=args.reason,
                allow_publication=args.allow_publication, confirmed=args.confirm)
        elif args.command == "reviews":
            from .admin_decisions import get_reviews
            result = get_reviews(runtime, project, args.problem, args.limit)
        elif args.command == "governance-propose":
            from .admin_governance import propose_governance
            result = propose_governance(runtime, project, **json.loads(Path(args.file).read_text(encoding="utf-8-sig")))
        elif args.command == "governance-execute":
            from .admin_governance import execute_governance
            result = execute_governance(runtime, project, args.proposal_id)
        elif args.command == "sync":
            if args.backfill:
                result = {"backfill": runtime.enqueue_sync(project), "sync": runtime.sync_once(project, args.retry)}
            else:
                result = runtime.sync_once(project, args.retry)
        elif args.command == "sync-list": result = runtime.sync_list(project, state=args.state, limit=args.limit, offset=args.offset)
        elif args.command == "sync-read": result = runtime.sync_read(project, args.operation_id)
        elif args.command == "sync-batch": result = runtime.sync_batch(project, max_items=args.max_items, max_seconds=args.max_seconds)
        else: raise ContractError("unknown command")
        print(encode(result))
        return 0
    except (ContractError, OSError, ValueError, sqlite3.Error) as exc:
        print(encode({"status": "error", "reason": str(exc)}), file=sys.stderr)
        return 1
    finally:
        if runtime:
            runtime.close()


if __name__ == "__main__":
    raise SystemExit(main())
