import os
import django


def clean(value):
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    lowered = text.lower()
    if lowered in ("null", "none", "undefined", "n/a", "na"):
        return ""
    if text in ("Chưa cung cấp", "Chưa xác định"):
        return ""
    return text


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "chatdash.settings")
    django.setup()

    from core.models import Customer

    updated = 0
    for customer in Customer.objects.select_related("conversation"):
        metadata = customer.conversation.metadata or {}
        current = clean(customer.name)
        explicit = (
            clean(metadata.get("customer_name"))
            or clean(metadata.get("ten_khach_hang"))
            or clean(metadata.get("ho_ten"))
        )
        fallback = clean(metadata.get("user_name"))
        new_name = None

        if explicit and current != explicit and (not current or current == fallback):
            new_name = explicit
        elif not current and fallback:
            new_name = fallback

        if new_name:
            customer.name = new_name
            customer.save(update_fields=["name"])
            updated += 1

    print("Updated", updated, "customers")


if __name__ == "__main__":
    main()
