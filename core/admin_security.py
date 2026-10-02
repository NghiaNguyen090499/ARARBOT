"""Admin helpers for handling sensitive fields without rendering stored values."""

from django import forms


class PreserveSensitiveFieldsAdminMixin:
    """Render sensitive fields empty and preserve stored values when left blank."""

    sensitive_fields = ()
    sensitive_placeholder = "Để trống để giữ nguyên giá trị hiện tại"

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        for field_name in self.sensitive_fields:
            field = form.base_fields.get(field_name)
            if not field:
                continue
            if obj:
                field.required = False
            field.widget = forms.PasswordInput(
                render_value=False,
                attrs={
                    "autocomplete": "new-password",
                    "placeholder": self.sensitive_placeholder,
                },
            )
        return form

    def preserve_sensitive_fields(self, obj, form, change):
        if change and self.sensitive_fields:
            stored = type(obj).objects.filter(pk=obj.pk).only(*self.sensitive_fields).first()
            if stored:
                for field_name in self.sensitive_fields:
                    if field_name in form.cleaned_data and not form.cleaned_data.get(field_name):
                        setattr(obj, field_name, getattr(stored, field_name))

    def save_model(self, request, obj, form, change):
        self.preserve_sensitive_fields(obj, form, change)
        super().save_model(request, obj, form, change)
