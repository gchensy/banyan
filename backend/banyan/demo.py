"""``banyan seed-demo``: something to look at on every screen (docs/10 §8).

Everything goes through the services, so demo data obeys the same rules as real data: variants are
validated and approved, publishing runs the manual channel's state machine, numbers are filed into
their windows, and account snapshots track multi-week follower growth. Multi-platform, multi-topic,
and multi-format history populates all five history analytics dimensions, rule-based topic
suggestions, and weekly report generation deterministically on both SQLite and PostgreSQL.
"""

import io
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import flows  # noqa: F401 - registers the job types the publishing service enqueues
from .actors import Actor
from .clock import utcnow
from .config import Settings
from .db.base import Database
from .models import PublishTarget, User
from .services import (
    account_analytics,
    accounts,
    contents,
    ideas,
    identity,
    materials,
    metrics,
    publishing,
    wordlists,
)
from .services.contents import MediaRef, VariantInput

DEMO_ADMIN = "demo"
DEMO_MEMBER = "demo2"


class AlreadySeeded(Exception):
    pass


class NotEmpty(Exception):
    """seed-demo would add a demo administrator (with a printed password) to a database in use."""


class SeedFailed(Exception):
    """Seeding stopped partway; the users exist, so a rerun refuses. Start from an empty database."""


@dataclass
class Seeded:
    password: str
    generated_password: bool
    counts: dict[str, int] = field(default_factory=dict)


def _image(
    width: int, height: int, top: tuple[int, int, int], bottom: tuple[int, int, int], label: str
) -> bytes:
    """A gradient card, so the material library has real pictures without shipping any."""
    image = Image.new("RGB", (width, height), top)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(height - 1, 1)
        colour = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True))
        draw.line([(0, y), (width, y)], fill=colour)
    draw.rectangle(
        [width // 12, height // 12, width - width // 12, height - height // 12],
        outline=(255, 255, 255),
        width=6,
    )
    draw.text((width // 8, height // 8), label, fill=(255, 255, 255))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _write_and_approve(
    session: Session, actor: Actor, content_id: uuid.UUID, platform: str, data: VariantInput
) -> None:
    variant = contents.write_variant(session, actor, content_id, platform, data, expected_version=0)
    if variant.status != "valid":
        raise RuntimeError(f"demo variant {platform} did not validate: {variant.validation}")
    contents.approve_variant(session, actor, content_id, platform, expected_version=variant.version)


def _local_dt(day: date, hour: int, tz: ZoneInfo, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, 0, tzinfo=tz).astimezone(UTC)


def seed(db: Database, settings: Settings, password: str | None = None, *, force: bool = False) -> Seeded:
    """Demo data into an empty database. ``force`` allows a database that already has users (a demo
    administrator with a printed password is the last thing a real instance needs)."""
    generated = not password
    password = password or secrets.token_urlsafe(12)
    # Fail before writing anything when the media directory is unusable.
    media_dir = settings.data_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    probe = media_dir / ".seed-demo-probe"
    probe.write_bytes(b"")
    probe.unlink()
    with db.session() as session:
        if session.scalar(select(User.id).where(User.username == DEMO_ADMIN)) is not None:
            raise AlreadySeeded(f"user '{DEMO_ADMIN}' already exists")
        if not force and session.scalar(select(User.id).limit(1)) is not None:
            raise NotEmpty(
                "this database already has users; seed-demo is for an empty one (--force to add anyway)"
            )
        admin = identity.create_user(
            session,
            username=DEMO_ADMIN,
            email="demo@example.com",
            password=password,
            display_name="Demo 运营",
            role="admin",
        )
        identity.create_user(
            session,
            username=DEMO_MEMBER,
            email="demo2@example.com",
            password=password,
            display_name="Demo 协作者",
            role="member",
        )
        session.commit()
        actor = Actor.human(admin.id, "admin")

    try:
        counts = _fill(db, settings, actor)
    except Exception as error:
        raise SeedFailed(
            f"seeding stopped partway ({type(error).__name__}: {error}); the demo users exist now, so start "
            "again from an empty data directory or database"
        ) from error
    return Seeded(password=password, generated_password=generated, counts=counts)


def _fill(db: Database, settings: Settings, actor: Actor) -> dict[str, int]:
    counts: dict[str, int] = {}
    now = utcnow()
    tz = ZoneInfo(settings.timezone)
    local_today = now.astimezone(tz).date()
    current_monday = local_today - timedelta(days=local_today.weekday())
    last_monday = current_monday - timedelta(days=7)

    with db.session() as session:
        made = {
            "xiaohongshu": accounts.create_account(
                session,
                actor,
                platform="xiaohongshu",
                display_name="开源工具日记",
                handle="5f1e0c2a000000000100abcd",
                positioning="给独立开发者的开源工具与效率方法，图文为主，每周三篇",
                cadence="每周 3 篇",
            ),
            "x": accounts.create_account(
                session,
                actor,
                platform="x",
                display_name="Banyan Demo",
                handle="@banyan_demo",
                positioning="Build-in-public notes on Banyan, in English and Chinese",
                cadence="daily",
            ),
            "bilibili": accounts.create_account(
                session,
                actor,
                platform="bilibili",
                display_name="开源工具实验室",
                handle="12345678",
                positioning="开源工具上手视频与专栏",
                cadence="每周 1 期",
            ),
            "zhihu": accounts.create_account(
                session,
                actor,
                platform="zhihu",
                display_name="效率工具研究员",
                handle="banyan-demo",
                positioning="长文：工具选型、工作流拆解",
                cadence="每两周 1 篇",
            ),
        }
        counts["accounts"] = len(made)
        wordlists.replace(session, actor, "sensitive", ["最好", "第一", "绝对"])
        wordlists.replace(session, actor, "commercial", ["合作", "推广"])

        # Deterministic 35-day account snapshots anchored to last completed Mon-Sun week so 30d
        # growth cards and weekly follower net-gain metrics work identically on every weekday.
        snapshot_offsets = (-28, -21, -14, -7, 0, 6)
        snapshot_specs: dict[str, list[dict[str, int | None]]] = {
            "xiaohongshu": [
                {
                    "followers": 4200,
                    "following": 180,
                    "posts_count": 32,
                    "likes_total": 18200,
                    "collects_total": 9400,
                },
                {
                    "followers": 4310,
                    "following": 182,
                    "posts_count": 33,
                    "likes_total": 18900,
                    "collects_total": 9820,
                },
                {
                    "followers": 4450,
                    "following": 184,
                    "posts_count": 34,
                    "likes_total": 19750,
                    "collects_total": 10300,
                },
                {
                    "followers": 4590,
                    "following": 185,
                    "posts_count": 35,
                    "likes_total": 20600,
                    "collects_total": 10840,
                },
                {
                    "followers": 4720,
                    "following": 186,
                    "posts_count": 36,
                    "likes_total": 21400,
                    "collects_total": 11350,
                },
                {
                    "followers": 4860,
                    "following": 186,
                    "posts_count": 37,
                    "likes_total": 22350,
                    "collects_total": 11920,
                },
            ],
            "x": [
                {"followers": 2100, "following": 310, "posts_count": 120, "likes_total": 6100},
                {"followers": 2165, "following": 312, "posts_count": 122, "likes_total": 6350},
                {"followers": 2230, "following": 314, "posts_count": 124, "likes_total": 6620},
                {"followers": 2310, "following": 315, "posts_count": 126, "likes_total": 6980},
                {"followers": 2390, "following": 316, "posts_count": 127, "likes_total": 7290},
                {"followers": 2480, "following": 318, "posts_count": 129, "likes_total": 7640},
            ],
            "bilibili": [
                {
                    "followers": 6100,
                    "following": 95,
                    "posts_count": 48,
                    "likes_total": 31500,
                    "reads_total": 142000,
                },
                {
                    "followers": 6210,
                    "following": 95,
                    "posts_count": 49,
                    "likes_total": 32400,
                    "reads_total": 148500,
                },
                {
                    "followers": 6340,
                    "following": 96,
                    "posts_count": 50,
                    "likes_total": 33600,
                    "reads_total": 156000,
                },
                {
                    "followers": 6470,
                    "following": 96,
                    "posts_count": 51,
                    "likes_total": 34900,
                    "reads_total": 164200,
                },
                {
                    "followers": 6590,
                    "following": 97,
                    "posts_count": 52,
                    "likes_total": 36100,
                    "reads_total": 171800,
                },
                {
                    "followers": 6720,
                    "following": 97,
                    "posts_count": 54,
                    "likes_total": 37450,
                    "reads_total": 180500,
                },
            ],
            "zhihu": [
                {
                    "followers": 3300,
                    "following": 140,
                    "posts_count": 21,
                    "likes_total": 12800,
                    "reads_total": 96000,
                    "collects_total": 5200,
                },
                {
                    "followers": 3350,
                    "following": 140,
                    "posts_count": 21,
                    "likes_total": 13150,
                    "reads_total": 99200,
                    "collects_total": 5380,
                },
                {
                    "followers": 3410,
                    "following": 141,
                    "posts_count": 22,
                    "likes_total": 13600,
                    "reads_total": 103100,
                    "collects_total": 5610,
                },
                {
                    "followers": 3465,
                    "following": 141,
                    "posts_count": 22,
                    "likes_total": 14050,
                    "reads_total": 107000,
                    "collects_total": 5840,
                },
                {
                    "followers": 3520,
                    "following": 142,
                    "posts_count": 23,
                    "likes_total": 14500,
                    "reads_total": 111200,
                    "collects_total": 6090,
                },
                {
                    "followers": 3590,
                    "following": 142,
                    "posts_count": 24,
                    "likes_total": 15120,
                    "reads_total": 116400,
                    "collects_total": 6390,
                },
            ],
        }
        acc_snap_count = 0
        for platform_code, series_rows in snapshot_specs.items():
            acc = made[platform_code]
            for offset_days, values in zip(snapshot_offsets, series_rows, strict=True):
                account_analytics.record_manual_snapshot(
                    session,
                    actor,
                    acc.id,
                    values,
                    captured_on=last_monday + timedelta(days=offset_days),
                    timezone=settings.timezone,
                )
                acc_snap_count += 1
        counts["account_snapshots"] = acc_snap_count
        session.commit()

    with db.session() as session:
        pictures = [
            ("封面-3比4", 900, 1200, (37, 99, 235), (14, 165, 233), ["封面", "开源"], "original"),
            ("内页-流程图", 900, 1200, (5, 150, 105), (16, 185, 129), ["流程", "开源"], "original"),
            ("横版-B站封面", 1600, 900, (234, 88, 12), (244, 114, 182), ["封面", "B站"], "licensed"),
            ("方图-X配图", 1080, 1080, (79, 70, 229), (168, 85, 247), ["X"], "cc0"),
        ]
        stored = {}
        for title, w, h, top, bottom, tags, license in pictures:
            result = materials.upload(
                session,
                actor,
                io.BytesIO(_image(w, h, top, bottom, title)),
                data_dir=settings.data_dir,
                max_bytes=settings.max_upload_mb * 1024 * 1024,
                filename=f"{title}.png",
                title=title,
                tags=tags,
                license=license,
                license_expires_on=(local_today + timedelta(days=5)) if license == "licensed" else None,
            )
            stored[title] = result.material.id
        materials.create_text(
            session, actor, kind="hook", title="反问式开头", body="你还在一个平台一个平台地复制粘贴吗？"
        )
        materials.create_text(
            session, actor, kind="tagset", title="小红书-开源", body="#开源\n#效率工具\n#独立开发"
        )
        materials.create_text(
            session, actor, kind="template", title="周报骨架", body="本周做了：{{points}}\n下周计划：{{next}}"
        )
        session.commit()
        counts["materials"] = len(pictures) + 3

    with db.session() as session:
        topics_pool = [
            ("一稿多发：怎么写一份能改成四个平台的母稿", ["一稿多发", "写作"], 82, "writing"),
            ("小红书封面 3:4 的十个模板", ["小红书", "封面"], 76, "researching"),
            ("X 推文串怎么写才不掉粉", ["X", "写作"], 64, "inbox"),
            ("B站专栏和知乎长文的差别", ["B站", "知乎", "写作"], 58, "inbox"),
            ("开源项目第一次发布清单", ["开源", "发布"], 71, "scheduled"),
            ("用数据决定下一个选题", ["数据", "选题"], 69, "writing"),
            ("给独立开发者的五个效率工具", ["效率工具"], 55, "inbox"),
            ("自托管一年的复盘", ["自托管", "复盘"], 47, "done"),
            ("为什么不做浏览器自动化", ["风控"], None, "dropped"),
            ("周报怎么写才有人看", ["周报", "写作"], 40, "inbox"),
        ]
        made_ideas = [
            ideas.create_idea(
                session,
                actor,
                title=title,
                note="",
                topics=topics,
                score=score,
                status=status,
                scheduled_for=(current_monday + timedelta(days=2)) if status == "scheduled" else None,
            )
            for title, topics, score, status in topics_pool
        ]
        counts["ideas"] = len(made_ideas)

        # Content 1 (dynamic, X thread + B站 + 小红书 awaiting_manual)
        dynamic = ideas.idea_to_content(
            session,
            actor,
            made_ideas[0].id,
            content_type="dynamic",
            platforms=["xiaohongshu", "x", "bilibili"],
        )
        dynamic.title, dynamic.summary = "Banyan 0.1：一稿多发", "写一次，四个平台各一版，发布前就把问题拦下"
        dynamic.body_md = "母稿：Banyan 是自托管的社媒运营工具……"
        _write_and_approve(
            session,
            actor,
            dynamic.id,
            "xiaohongshu",
            VariantInput(
                title="一稿四发的开源工具",
                body="写一次母稿，小红书、X、B站、知乎各出一版。\n发布前自动检查字数、标签和图片比例。",
                tags=["开源", "效率工具", "独立开发"],
                media=[MediaRef(stored["封面-3比4"]), MediaRef(stored["内页-流程图"])],
            ),
        )
        _write_and_approve(
            session,
            actor,
            dynamic.id,
            "x",
            VariantInput(
                body="Write once, adapt for four platforms, check limits before you post. Banyan 0.1 is out.",
                tags=["opensource"],
                extra={
                    "thread": [
                        "It never posts for you on 小红书: a person always clicks publish.",
                        "Self-hosted, SQLite by default.",
                    ]
                },
                media=[MediaRef(stored["方图-X配图"])],
            ),
        )
        _write_and_approve(
            session,
            actor,
            dynamic.id,
            "bilibili",
            VariantInput(body="Banyan 0.1 发布：一份母稿，四个平台的版本。", tags=["开源", "效率"]),
        )

        # Content 2 (article, 知乎 + B站 — published in last completed Mon-Sun week)
        article = ideas.idea_to_content(
            session, actor, made_ideas[5].id, content_type="article", platforms=["zhihu", "bilibili"]
        )
        article.title = "用数据决定下一个选题"
        for platform in ("zhihu", "bilibili"):
            _write_and_approve(
                session,
                actor,
                article.id,
                platform,
                VariantInput(
                    title="用数据决定下一个选题：一个自媒体人的复盘",
                    body=(
                        "## 为什么要看 D+7\n\n首日数据看的是推荐，第七天才看得出内容本身……\n\n"
                        "## 中位数而不是平均数\n\n……"
                    ),
                    tags=["数据", "选题"],
                ),
            )

        # Content 3 (dynamic, 小红书 + plain X dynamic + B站 — published in last completed week)
        multi_visual = contents.create_content(
            session,
            actor,
            content_type="dynamic",
            title="开源工具多平台配图指南",
            summary="3:4 竖图、16:9 横图与 1:1 方图一次裁切到位",
            body_md="母稿：多平台发布前，先把图片比例按平台预设裁好……",
            topics=["一稿多发", "开源"],
            platforms=["xiaohongshu", "x", "bilibili"],
        )
        _write_and_approve(
            session,
            actor,
            multi_visual.id,
            "xiaohongshu",
            VariantInput(
                title="多平台配图比例速查表",
                body="小红书 3:4、X 16:9、B站封面 16:9，一次裁切直接用。",
                tags=["开源", "封面", "效率工具"],
                media=[MediaRef(stored["封面-3比4"])],
            ),
        )
        _write_and_approve(
            session,
            actor,
            multi_visual.id,
            "x",
            VariantInput(
                body="Aspect-ratio presets save hours every week: 3:4 portrait, 16:9 landscape, 1:1 square.",
                tags=["opensource", "workflow"],
                media=[MediaRef(stored["方图-X配图"])],
            ),
        )
        _write_and_approve(
            session,
            actor,
            multi_visual.id,
            "bilibili",
            VariantInput(body="多平台配图比例一图看懂：发动态不裁坏封面。", tags=["开源", "封面"]),
        )

        # Content 4 (dynamic, third content in topic "一稿多发" -> powers >=3 series progression!)
        series_third = contents.create_content(
            session,
            actor,
            content_type="dynamic",
            title="一人公司的内容流水线",
            summary="选题池到多平台复盘的每周节奏",
            body_md="母稿：用选题池、母稿、变体与周报把内容做成稳定流水线……",
            topics=["一稿多发", "效率工具"],
            platforms=["xiaohongshu", "x", "bilibili"],
        )
        _write_and_approve(
            session,
            actor,
            series_third.id,
            "xiaohongshu",
            VariantInput(
                title="一人公司每周内容流水线",
                body="周一复盘周报、周二写母稿、周三到周五分发并记录 D+7 数据。",
                tags=["效率工具", "独立开发"],
                media=[MediaRef(stored["内页-流程图"])],
            ),
        )
        _write_and_approve(
            session,
            actor,
            series_third.id,
            "x",
            VariantInput(
                body="How a solo creator runs a 4-platform publishing pipeline without burning out.",
                tags=["indiehacker", "workflow"],
                extra={
                    "thread": [
                        "1. Pick topics backed by D+7 median ER.",
                        "2. Write one master draft and adapt per platform.",
                    ]
                },
                media=[MediaRef(stored["方图-X配图"])],
            ),
        )
        _write_and_approve(
            session,
            actor,
            series_third.id,
            "bilibili",
            VariantInput(body="独立开发者的每周内容流水线复盘。", tags=["效率工具", "复盘"]),
        )

        # Content 5: article on high-ER topic "工作流拆解" published >60d ago for topic suggestions.
        workflow_deep = contents.create_content(
            session,
            actor,
            content_type="article",
            title="独立开发者的内容工作流拆解",
            summary="从素材收集到数据回流的全链路工作流拆解",
            body_md="母稿：拆解个人创作者如何用本地工具搭建可持续的内容工作流……",
            topics=["工作流拆解"],
            platforms=["zhihu", "bilibili"],
        )
        for platform in ("zhihu", "bilibili"):
            _write_and_approve(
                session,
                actor,
                workflow_deep.id,
                platform,
                VariantInput(
                    title="独立开发者的内容工作流拆解：一套可复用的长文框架",
                    body=(
                        "## 为什么需要结构化工作流\n\n把灵感、素材、母稿、校验与数据复盘拆成独立环节……\n\n"
                        "## 复盘闭环\n\n用中位数和箱线图看清真正有效的内容方向……"
                    ),
                    tags=["工作流", "效率工具"],
                ),
            )

        session.commit()
        counts["contents"] = 5

        job_dynamic = publishing.create_job(
            session,
            actor,
            content_id=dynamic.id,
            targets=[publishing.TargetSpec(p) for p in ("xiaohongshu", "x", "bilibili")],
            idempotency_key=f"demo-{dynamic.id}",
        ).job
        job_article = publishing.create_job(
            session,
            actor,
            content_id=article.id,
            targets=[publishing.TargetSpec(p) for p in ("zhihu", "bilibili")],
            idempotency_key=f"demo-{article.id}",
        ).job
        job_visual = publishing.create_job(
            session,
            actor,
            content_id=multi_visual.id,
            targets=[publishing.TargetSpec(p) for p in ("xiaohongshu", "x", "bilibili")],
            idempotency_key=f"demo-{multi_visual.id}",
        ).job
        job_series = publishing.create_job(
            session,
            actor,
            content_id=series_third.id,
            targets=[publishing.TargetSpec(p) for p in ("xiaohongshu", "x", "bilibili")],
            idempotency_key=f"demo-{series_third.id}",
        ).job
        job_workflow = publishing.create_job(
            session,
            actor,
            content_id=workflow_deep.id,
            targets=[publishing.TargetSpec(p) for p in ("zhihu", "bilibili")],
            idempotency_key=f"demo-{workflow_deep.id}",
        ).job
        session.commit()
        target_ids = [
            t.id
            for job in (job_dynamic, job_article, job_visual, job_series, job_workflow)
            for t in job.targets
        ]

    # The manual channel's prefill, as the worker would run it (the CLI has no worker running).
    for target_id in target_ids:
        ticket = publishing.start_dispatch(db, target_id, 0, settings.data_dir)
        if ticket is None:
            raise RuntimeError(f"demo target {target_id} did not prefill")
        publishing.finish_dispatch(db, target_id, 0, state="awaiting_manual", handle=None, filled_url=None)

    with db.session() as session:
        targets = {
            (t.job_id, t.variant.platform_code): t
            for t in session.scalars(select(PublishTarget).where(PublishTarget.id.in_(target_ids)))
        }
        # Anchor every historical publish to deterministic local times relative to last_monday so
        # every snapshot is strictly in the past and SQLite/PostgreSQL produce identical analytics.
        t_two_weeks_ago = _local_dt(last_monday - timedelta(days=6), 10, tz)
        t_three_weeks_ago = _local_dt(last_monday - timedelta(days=14), 19, tz)
        t_last_week_wed = _local_dt(last_monday + timedelta(days=2), 20, tz)
        t_last_week_fri = _local_dt(last_monday + timedelta(days=4), 12, tz)
        t_old_workflow = _local_dt(last_monday - timedelta(days=63), 21, tz)

        # 小红书 on job_dynamic stays awaiting_manual: a person still has to post it and paste the link back.
        published = [
            (
                (job_dynamic.id, "x"),
                t_two_weeks_ago,
                [(30, 1800, 64, 9, 12, 21), (7 * 24 + 3, 5200, 140, 22, 31, 58)],
            ),
            (
                (job_dynamic.id, "bilibili"),
                t_two_weeks_ago,
                [(28, 900, 77, 15, 6, 40), (7 * 24 + 5, 3100, 260, 41, 18, 133)],
            ),
            (
                (job_article.id, "zhihu"),
                t_last_week_wed,
                [(26, 640, 52, 11, 3, 37)],
            ),
            (
                (job_article.id, "bilibili"),
                t_last_week_wed,
                [(31, 420, 18, 4, 1, 9)],
            ),
            (
                (job_visual.id, "xiaohongshu"),
                t_last_week_fri,
                [(27, 2400, 145, 28, 19, 162)],
            ),
            (
                (job_visual.id, "x"),
                t_last_week_fri,
                [(27, 1600, 48, 6, 11, 15)],
            ),
            (
                (job_visual.id, "bilibili"),
                t_last_week_fri,
                [(29, 1100, 66, 12, 5, 38)],
            ),
            (
                (job_series.id, "xiaohongshu"),
                t_three_weeks_ago,
                [(28, 1950, 110, 19, 14, 122), (7 * 24 + 4, 4800, 320, 54, 38, 290)],
            ),
            (
                (job_series.id, "x"),
                t_three_weeks_ago,
                [(28, 1500, 52, 8, 10, 18), (7 * 24 + 4, 4200, 168, 24, 36, 66)],
            ),
            (
                (job_series.id, "bilibili"),
                t_three_weeks_ago,
                [(30, 1050, 68, 11, 6, 41), (7 * 24 + 6, 2900, 210, 34, 16, 118)],
            ),
            (
                (job_workflow.id, "zhihu"),
                t_old_workflow,
                [(28, 1200, 120, 22, 14, 84), (7 * 24 + 3, 3600, 390, 62, 44, 260)],
            ),
            (
                (job_workflow.id, "bilibili"),
                t_old_workflow,
                [(30, 950, 82, 14, 9, 55), (7 * 24 + 4, 2500, 245, 38, 22, 155)],
            ),
        ]
        for idx, (key, when, readings) in enumerate(published, start=1):
            target = targets[key]
            publishing.manual_done(
                session,
                actor,
                target.id,
                post_url=f"https://example.com/demo/{key[1]}/post-{idx:02d}",
                published_at=when,
            )
            for hours, views, likes, comments, shares, saves in readings:
                metrics.record(
                    session,
                    actor,
                    target.id,
                    {"views": views, "likes": likes, "comments": comments, "shares": shares, "saves": saves},
                    captured_at=when + timedelta(hours=hours),
                )
        session.commit()
        counts["published"] = len(published)

    with db.session() as session:
        saved = [
            ideas.create_bookmark(
                session,
                actor,
                url="https://example.com/bookmarks/thread-101",
                platform_code="x",
                author="@someone_builds",
                title="How I grew to 10k by posting threads daily",
                excerpt="Start with the result, then the three steps that got you there…",
                metrics={"views": 120000, "likes": 2400},
                hook="结果先行：第一句就是数字",
                structure="结果 → 三步 → 每步一个反例 → 号召",
                takeaway="把结论放第一句，每条推文只讲一件事",
                topics=["X", "写作"],
            ),
            ideas.create_bookmark(
                session,
                actor,
                url="https://example.com/bookmarks/xhs-202",
                platform_code="xiaohongshu",
                author="效率博主小林",
                title="我用的 7 个免费效率工具",
                excerpt="第三个真的救了我……",
                metrics={"likes": 5600, "saves": 8900},
                topics=["效率工具"],
            ),
            ideas.create_bookmark(
                session,
                actor,
                url="https://example.com/bookmarks/zhihu-303",
                platform_code="zhihu",
                author="某产品经理",
                title="自托管工具值得吗",
                excerpt="从成本、隐私和维护三个角度看……",
                takeaway="用对比表收尾，读者愿意收藏",
                topics=["自托管"],
            ),
        ]
        ideas.bookmark_to_idea(session, actor, saved[0].id)
        session.commit()
        counts["bookmarks"] = len(saved)
    return counts
