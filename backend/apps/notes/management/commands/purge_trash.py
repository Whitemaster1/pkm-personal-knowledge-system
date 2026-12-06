"""定期清理回收站过期软删除笔记的 Django 管理命令。"""

from django.core.management.base import BaseCommand, CommandError

from apps.notes.models import TRASH_RETENTION_DAYS
from apps.notes.services.trash import purge_expired_trash


class Command(BaseCommand):
    """清理超过指定保留天数的已软删除笔记及其级联子表记录。"""

    help = "定期清理回收站中超过保留天数的软删除笔记（支持 --days 与 --dry-run 预演）"

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--days",
            type=int,
            default=TRASH_RETENTION_DAYS,
            help=f"回收站保留天数（默认 {TRASH_RETENTION_DAYS} 天，须为非负整数）",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="仅预演统计待清理条目，不实际删除数据库记录",
        )

    def handle(self, *args, **options) -> None:
        days = options["days"]
        dry_run = bool(options["dry_run"])

        if days < 0:
            raise CommandError("--days 参数必须为大于或等于 0 的整数")

        try:
            stats = purge_expired_trash(days=days, dry_run=dry_run)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        cutoff_str = stats["cutoff"].isoformat()
        if dry_run:
            self.stdout.write(
                self.style.SUCCESS(
                    f"[DRY-RUN] 保留天数={stats['days']} 截止时间={cutoff_str} | "
                    f"待清理笔记={stats['matched_notes']} "
                    f"关联版本={stats['matched_versions']} "
                    f"关联双链={stats['matched_links']} "
                    f"将置空附件={stats['matched_attachments']}"
                )
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"[EXECUTE] 保留天数={stats['days']} 截止时间={cutoff_str} | "
                f"已清理笔记={stats['deleted_notes']} "
                f"级联版本={stats['deleted_versions']} "
                f"级联双链={stats['deleted_links']} "
                f"已置空附件={stats['detached_attachments']}"
            )
        )
