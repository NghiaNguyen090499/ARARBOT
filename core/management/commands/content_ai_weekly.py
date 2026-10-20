"""
Lịch tuần của AI soạn nội dung (chạy sáng thứ 2 bằng cron trên host):

1. Lấy chủ đề đầu hàng chờ (hết thì nhờ AI gợi ý thêm) -> AI soạn 1 bài SEO NHÁP.
2. Bài đã xuất bản gần nhất chưa có bài Fanpage do AI viết -> 3 bài Fanpage NHÁP.

Không xuất bản, không đăng gì: mọi thứ nằm ở /bai-viet/ và /fanpage/ chờ admin duyệt.
Hết hạn mức tháng thì dừng và ghi log, không báo lỗi ồn ào.

    python manage.py content_ai_weekly [--dry-run]
"""
from django.core.management.base import BaseCommand

from core import content_ai
from core.models import Article, ContentTopic, FanpagePost


class Command(BaseCommand):
    help = 'AI soạn nháp 1 bài SEO + 3 bài Fanpage cho tuần này (chờ người duyệt).'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Chỉ in việc sẽ làm, không gọi AI.')

    def handle(self, *args, **options):
        dry = options['dry_run']
        status = content_ai.budget_status()
        self.stdout.write(f"Hạn mức: {status['spent']}/{status['budget']} USD · model {status['model']}")
        if not status['configured']:
            self.stdout.write('Bỏ qua: chưa có khoá OpenRouter.')
            return
        if status['exhausted']:
            self.stdout.write('Bỏ qua: đã hết hạn mức tháng này.')
            return

        self._article(dry)
        self._fanpage(dry)

    def _run(self, kind, params, article=None):
        try:
            run = content_ai.start(kind, params, article=article, background=False)
        except content_ai.ContentAIError as exc:
            self.stdout.write(f'{kind}: không chạy được — {exc}')
            return None
        if run.status != 'done':
            self.stdout.write(f'{kind}: lỗi — {run.error}')
            return None
        self.stdout.write(f'{kind}: xong, {run.cost_usd} USD — {run.output}')
        return run

    def _article(self, dry):
        topic = ContentTopic.objects.filter(status='pending').order_by('created_at').first()
        if topic is None:
            self.stdout.write('Hàng chờ trống: nhờ AI gợi ý chủ đề.')
            if dry:
                return
            if not self._run('topics', {'count': 5}):
                return
            topic = ContentTopic.objects.filter(status='pending').order_by('created_at').first()
            if topic is None:
                return
        self.stdout.write(f'Soạn bài cho chủ đề: {topic.title}')
        if dry:
            return
        self._run('article', {
            'topic': topic.title, 'keyword': topic.keyword, 'audience': topic.audience,
            'notes': topic.notes, 'topic_id': topic.pk,
        })

    def _fanpage(self, dry):
        done = {
            key.split(':')[1]
            for key in FanpagePost.objects.filter(ai_generated=True).values_list('source_key', flat=True)
            if key.startswith('ai:')
        }
        article = (
            Article.objects.filter(status='published').exclude(slug__in=done)
            .order_by('-published_on', '-updated_at').first()
        )
        if article is None:
            self.stdout.write('Mọi bài đã xuất bản đều đã có bài Fanpage do AI viết.')
            return
        self.stdout.write(f'Viết 3 bài Fanpage từ: {article.title}')
        if dry:
            return
        self._run('fanpage', {'article_id': article.pk}, article=article)
