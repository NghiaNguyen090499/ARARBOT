from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from django.contrib.auth import get_user_model

from .bot_context import build_bot_instructions, enrich_flowise_question, process_bot_document
from .models import BotConfig, BotDocument


class BotContextTests(TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.override = override_settings(MEDIA_ROOT=Path(self.temp_dir.name))
        self.override.enable()
        self.addCleanup(self.override.disable)
        from core.admin_models import Company, UserRole

        # Cấu hình bot khoá theo tài khoản. Trước đây các test này gọi
        # build_bot_instructions() trống trơn và dựa vào fallback "công ty mặc
        # định"; fallback đó đã bị bỏ vì nó lặng lẽ trả prompt của tenant khác,
        # nên giờ mọi lời gọi phải nói rõ chủ sở hữu.
        self.owner = get_user_model().objects.create_user(
            username='bot-owner', email='bot-owner@example.com', password='test-password',
        )
        self.company = Company.objects.create(
            name='Cửa hàng Mẫu', code='MAU', created_by=self.owner,
        )
        UserRole.objects.create(
            user=self.owner, company=self.company, role='admin', created_by=self.owner,
        )
        self.config = BotConfig.objects.create(
            company=self.company,
            owner=self.owner,
            name="Default Bot",
            channel="web",
            prompt="Luôn trả lời ngắn gọn.",
            is_active=True,
        )

    def test_process_text_document_and_add_relevant_context(self):
        document = BotDocument.objects.create(
            bot_config=self.config,
            name="Bảng giá",
            file=SimpleUploadedFile(
                "prices.txt",
                "iPhone 15 giá 15 triệu đồng\nGalaxy S24 giá 18 triệu đồng".encode(),
            ),
        )

        process_bot_document(document)
        document.refresh_from_db()
        self.assertEqual(document.processing_status, "ready")
        self.assertIn("iPhone 15", document.extracted_text)

        instructions = build_bot_instructions("iPhone 15 giá bao nhiêu?", owner=self.owner)
        self.assertIn("Luôn trả lời ngắn gọn.", instructions)
        self.assertIn("[Nguồn: Bảng giá]", instructions)
        self.assertIn("15 triệu", instructions)

    def test_unsupported_document_is_saved_as_failed(self):
        document = BotDocument.objects.create(
            bot_config=self.config,
            name="Legacy Word",
            file=SimpleUploadedFile("legacy.doc", b"not a docx"),
        )
        process_bot_document(document)
        document.refresh_from_db()
        self.assertEqual(document.processing_status, "failed")
        self.assertTrue(document.processing_error)

    def test_enrichment_keeps_original_customer_question(self):
        enriched = enrich_flowise_question(
            "Xin chào", "Content từ khách hàng: Xin chào", owner=self.owner,
        )
        self.assertIn("CHỈ DẪN CỦA BOT", enriched)
        self.assertTrue(enriched.endswith("Content từ khách hàng: Xin chào"))

    def test_channel_specific_bot_wins_over_web_fallback(self):
        facebook_bot = BotConfig.objects.create(
            company=self.company,
            owner=self.owner,
            name="Facebook Bot",
            channel="facebook",
            prompt="Chỉ dẫn riêng Facebook.",
            is_active=True,
        )
        BotDocument.objects.create(
            company=self.company,
            bot_config=facebook_bot,
            name="FAQ Facebook",
            type="text",
            extracted_text="Phí giao hàng Facebook là 20 nghìn đồng.",
            processing_status="ready",
        )

        instructions = build_bot_instructions(
            "Phí giao hàng bao nhiêu?",
            company=self.company,
            channel="facebook",
        )

        self.assertIn("Chỉ dẫn riêng Facebook.", instructions)
        self.assertNotIn("Luôn trả lời ngắn gọn.", instructions)
        self.assertIn("FAQ Facebook", instructions)

    def test_shared_document_is_available_to_selected_bot(self):
        BotDocument.objects.create(
            company=self.company,
            bot_config=None,
            name="Chính sách dùng chung",
            type="text",
            extracted_text="Đổi trả sản phẩm trong vòng 30 ngày.",
            processing_status="ready",
        )

        instructions = build_bot_instructions(
            "Đổi trả trong bao lâu?",
            company=self.company,
            bot_config=self.config,
        )

        self.assertIn("Chính sách dùng chung", instructions)
        self.assertIn("30 ngày", instructions)

    def test_irrelevant_document_is_not_injected(self):
        BotDocument.objects.create(
            company=self.company,
            bot_config=self.config,
            name="Chính sách tuyển dụng",
            type="text",
            extracted_text="Ứng viên gửi hồ sơ nhân sự qua email.",
            processing_status="ready",
        )

        instructions = build_bot_instructions(
            "Giá iPhone bao nhiêu?",
            company=self.company,
            bot_config=self.config,
        )

        self.assertNotIn("Chính sách tuyển dụng", instructions)

    def test_no_instructions_when_owner_cannot_be_determined(self):
        """
        Không biết bot thuộc về ai thì trả rỗng, không mượn cấu hình của người khác.

        Đây là điểm thay thế fallback "công ty mặc định" cũ: bot chạy không có
        chỉ dẫn còn hơn chạy bằng prompt và tài liệu của một tenant khác.
        """
        self.assertEqual(build_bot_instructions("Xin chào"), "")
        self.assertEqual(
            enrich_flowise_question("Xin chào", "Content từ khách hàng: Xin chào"),
            "Content từ khách hàng: Xin chào",
        )
