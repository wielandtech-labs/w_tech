from django.contrib import admin
from django.db import models
from .models import Image


@admin.register(Image)
class ImageAdmin(admin.ModelAdmin):
    list_display = ['title', 'slug', 'image', 'created']
    list_filter = ['created']

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        # Same choice as the public forms (images.forms.https_urlfield).
        if isinstance(db_field, models.URLField):
            kwargs.setdefault('assume_scheme', 'https')
        return super().formfield_for_dbfield(db_field, request, **kwargs)
