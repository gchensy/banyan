"""``banyan seed-demo``: something to look at on every screen (docs/10 §8).

Everything goes through the services, so demo data obeys the same rules as real data: variants are
validated and approved, publishing runs the manual channel's state machine, numbers are filed into
their windows. Two contents rather than one with four variants, because 知乎 takes only articles
and 小红书 / X take no articles (the registry, docs/02 §4).
"""

import io
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import flows  # noqa: F401 - registers the job types the publishing service enqueues
from .actors import Actor
from .clock import utcnow
from .config import Settings
from .db.base import Database
from .models import PublishTarget, User
from .services import accounts, contents, ideas, identity, materials, metrics, publishing, wordlists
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
                license_expires_on=(utcnow() + timedelta(days=5)).date() if license == "licensed" else None,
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
                scheduled_for=(utcnow() + timedelta(days=3)).date() if status == "scheduled" else None,
            )
            for title, topics, score, status in topics_pool
        ]
        counts["ideas"] = len(made_ideas)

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
        session.commit()
        counts["contents"] = 2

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
        session.commit()
        target_ids = [t.id for t in (*job_dynamic.targets, *job_article.targets)]

    # The manual channel's prefill, as the worker would run it (the CLI has no worker running).
    for target_id in target_ids:
        ticket = publishing.start_dispatch(db, target_id, 0, settings.data_dir)
        if ticket is None:
            raise RuntimeError(f"demo target {target_id} did not prefill")
        publishing.finish_dispatch(db, target_id, 0, state="awaiting_manual", handle=None, filled_url=None)

    now = utcnow()
    with db.session() as session:
        targets = {
            (t.job_id, t.variant.platform_code): t
            for t in session.scalars(select(PublishTarget).where(PublishTarget.id.in_(target_ids)))
        }
        # 小红书 stays awaiting_manual: a person still has to post it and paste the link back.
        published = [
            (
                (job_dynamic.id, "x"),
                now - timedelta(days=9),
                [(30, 1800, 64, 9, 12, 21), (7 * 24 + 3, 5200, 140, 22, 31, 58)],
            ),
            (
                (job_dynamic.id, "bilibili"),
                now - timedelta(days=9),
                [(28, 900, 77, 15, 6, 40), (7 * 24 + 5, 3100, 260, 41, 18, 133)],
            ),
            ((job_article.id, "zhihu"), now - timedelta(days=2), [(26, 640, 52, 11, 3, 37)]),
            ((job_article.id, "bilibili"), now - timedelta(days=2), [(31, 420, 18, 4, 1, 9)]),
        ]
        for key, when, readings in published:
            target = targets[key]
            publishing.manual_done(
                session,
                actor,
                target.id,
                post_url=f"https://example.com/demo/{key[1]}/{target.id.hex[:8]}",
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
