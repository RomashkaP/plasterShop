from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_safe

from .forms import MAX_COMMENT_LENGTH, PostBlockForm, PostBlockFormSet, PostForm
from .models import MAX_BLOCKS, Comment, Post, PostBlock


class PostBlockInline(admin.StackedInline):
    model = PostBlock
    form = PostBlockForm
    formset = PostBlockFormSet
    extra = 1
    max_num = MAX_BLOCKS

    class Media:
        js = ('blog_app/admin/blocks.js',)

    def get_formset(self, request, obj=None, **kwargs):
        return super().get_formset(request, obj, validate_max=True, absolute_max=MAX_BLOCKS * 2, **kwargs)

    def has_add_permission(self, request, obj):
        permission = 'change_post' if obj else 'add_post'
        return request.user.has_perm(f'blog_app.{permission}')

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm('blog_app.change_post')

    def has_delete_permission(self, request, obj=None):
        return obj is not None and self.has_change_permission(request, obj)

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm('blog_app.view_post') or self.has_change_permission(request, obj)


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    form = PostForm
    list_display = ('title', 'status', 'published_at', 'views')
    list_filter = ('status',)
    search_fields = ('title',)
    ordering = ('-time_in', '-pk')
    fields = (*PostForm.Meta.fields, 'published_at', 'preview_link')
    readonly_fields = ('published_at', 'preview_link')
    inlines = (PostBlockInline,)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if (request.method == 'POST' and request.resolver_match
                and request.resolver_match.url_name == 'blog_app_post_change'):
            # Django Admin wraps its change POST in a database transaction.
            return queryset.select_for_update()
        return queryset

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        form.can_publish = request.user.has_perm('blog_app.publish_post')
        status = form.base_fields.get('status')
        if status is not None:
            if obj and obj.status == Post.Status.PUBLISHED:
                status.choices = [(Post.Status.PUBLISHED, Post.Status.PUBLISHED.label)]
                status.help_text = 'Правки вступают в силу после сохранения.'
            elif not form.can_publish:
                status.choices = [(Post.Status.DRAFT, Post.Status.DRAFT.label)]
                status.help_text = 'Для публикации требуется отдельное разрешение.'
            else:
                status.help_text = 'Чтобы опубликовать статью, выберите «Опубликовано» и сохраните.'
        return form

    def get_urls(self):
        preview = self.admin_site.admin_view(require_safe(self.preview))
        return [path('<int:pk>/preview/', preview, name='blog_app_post_preview'), *super().get_urls()]

    @admin.display(description='Предварительный просмотр')
    def preview_link(self, obj):
        if not obj or not obj.pk:
            return 'Сохраните статью, чтобы открыть предпросмотр.'
        return format_html('<a href="{}">Открыть сохранённую статью</a>',
                           reverse('admin:blog_app_post_preview', args=[obj.pk]))

    def preview(self, request, pk):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        post = get_object_or_404(Post.objects.prefetch_related('blocks'), pk=pk)
        if not self.has_view_or_change_permission(request, post):
            raise PermissionDenied
        return render(request, 'blog_app/post_detail.html', {'post': post, 'preview': True})


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'text':
            kwargs['max_length'] = MAX_COMMENT_LENGTH
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'post':
            kwargs['queryset'] = Post.objects.filter(status=Post.Status.PUBLISHED)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
