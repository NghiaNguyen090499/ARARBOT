from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'

    def ready(self):
        # Register project-specific deploy checks (manage.py check --deploy)
        from . import checks  # noqa: F401

        # Register signals for daily activity history + Google Sheet sync
        from django.db.models.signals import post_save
        from django.db import transaction
        from .models import Message
        from .sales_models import SalesCustomer, SalesLead
        from .gsheet_sync import GSHEET_WEBAPP_URL, record_customer_daily_activity_by_id

        def record_daily_activity_after_commit(customer_id):
            transaction.on_commit(
                lambda: record_customer_daily_activity_by_id(customer_id)
            )

        def sync_customer_signal(sender, instance, **kwargs):
            customer_id = str(instance.pk)
            record_daily_activity_after_commit(customer_id)

            if GSHEET_WEBAPP_URL:
                enqueue_customer_after_commit(customer_id)

        def notify_lead_created_after_commit(lead_id):
            def _enqueue_notification():
                try:
                    from .tasks import notify_sales_lead_created_task

                    notify_sales_lead_created_task.delay(lead_id)
                except Exception:
                    import logging

                    logging.getLogger(__name__).warning(
                        "Failed to enqueue SalesLead created notification: lead_id=%s",
                        lead_id,
                        exc_info=True,
                    )

            transaction.on_commit(_enqueue_notification)

        def lead_created_signal(sender, instance, created, **kwargs):
            if created:
                notify_lead_created_after_commit(str(instance.pk))

        if GSHEET_WEBAPP_URL:
            def enqueue_customer_after_commit(customer_id):
                from .gsheet_sync import enqueue_customer_sync

                transaction.on_commit(lambda: enqueue_customer_sync(customer_id))

            def sync_lead_signal(sender, instance, **kwargs):
                if getattr(instance, 'customer_id', None):
                    enqueue_customer_after_commit(str(instance.customer_id))
            post_save.connect(
                sync_lead_signal,
                sender=SalesLead,
                weak=False,
                dispatch_uid='core.saleslead.gsheet_sync',
            )

        def inbound_message_signal(sender, instance, created, **kwargs):
            """
            Tin khách gửi vào là tín hiệu duy nhất chắc chắn có ở mọi kênh.

            Treo đường nạp hồ sơ vào đây thay vì vào từng webhook: Facebook,
            Zalo, widget và API đều đi qua Message, nên không kênh nào bị bỏ
            sót khi thêm kênh mới. Tin do nhân viên/bot gửi ra không mang thông
            tin khách nên không kích hoạt.
            """
            if not created or instance.direction != 'in':
                return

            def _enqueue():
                try:
                    from .tasks import schedule_profile_extraction

                    schedule_profile_extraction(instance.session_id)
                except Exception:
                    import logging

                    logging.getLogger(__name__).warning(
                        'Không hẹn được lượt trích xuất hồ sơ: session_id=%s',
                        instance.session_id,
                        exc_info=True,
                    )

            transaction.on_commit(_enqueue)

        post_save.connect(
            inbound_message_signal,
            sender=Message,
            weak=False,
            dispatch_uid='core.message.profile_extraction',
        )

        post_save.connect(
            lead_created_signal,
            sender=SalesLead,
            weak=False,
            dispatch_uid='core.saleslead.created_notification',
        )

        post_save.connect(
            sync_customer_signal,
            sender=SalesCustomer,
            weak=False,
            dispatch_uid='core.salescustomer.daily_activity_and_gsheet_sync',
        )
