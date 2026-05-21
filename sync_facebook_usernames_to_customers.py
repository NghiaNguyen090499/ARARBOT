import os
import django


INVALID_VALUES = {
    "null",
    "none",
    "undefined",
    "n/a",
    "na",
    "ch\u01b0a cung c\u1ea5p",
    "ch\u01b0a x\u00e1c \u0111\u1ecbnh",
}


def clean(value):
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    lowered = text.lower()
    if lowered in INVALID_VALUES:
        return ""
    return text


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "chatdash.settings")
    django.setup()

    from core.models import Conversation, Customer

    created = 0
    updated = 0
    skipped = 0

    for conversation in Conversation.objects.filter(channel="facebook").iterator():
        metadata = conversation.metadata or {}
        user_name = clean(metadata.get("user_name"))
        if not user_name:
            skipped += 1
            continue

        explicit = (
            clean(metadata.get("customer_name"))
            or clean(metadata.get("ten_khach_hang"))
            or clean(metadata.get("ho_ten"))
        )
        desired_name = explicit or user_name

        customer, was_created = Customer.objects.get_or_create(
            conversation=conversation,
            defaults={
                "name": desired_name,
                "chat_id": clean(metadata.get("chat_id")) or conversation.session_id,
                "source": "facebook_sync",
            },
        )
        if was_created:
            created += 1
            continue

        update_fields = []
        current_name = clean(customer.name)
        if explicit:
            if current_name != explicit:
                customer.name = explicit
                update_fields.append("name")
        elif not current_name and user_name:
            customer.name = user_name
            update_fields.append("name")

        if update_fields:
            customer.save(update_fields=update_fields)
            updated += 1
        else:
            skipped += 1

    print("Created", created, "customers")
    print("Updated", updated, "customers")
    print("Skipped", skipped, "conversations")


if __name__ == "__main__":
    main()
