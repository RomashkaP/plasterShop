from django import forms
from django.core.exceptions import ValidationError
from django.forms import BaseInlineFormSet

from .images import MAX_UPLOAD_BYTES
from .models import MAX_ARTICLE_IMAGES, Post, PostBlock


MAX_COMMENT_LENGTH = 3000


class PostForm(forms.ModelForm):
    can_publish = False

    class Meta:
        model = Post
        fields = ('title', 'excerpt', 'cover', 'cover_focus_x', 'cover_focus_y', 'status')

    def clean_status(self):
        status = self.cleaned_data['status']
        if self.instance.status == Post.Status.PUBLISHED and status != Post.Status.PUBLISHED:
            raise ValidationError('Опубликованную статью нельзя вернуть в черновики.')
        if status == Post.Status.PUBLISHED and self.instance.status != status and not self.can_publish:
            raise ValidationError('У вас нет разрешения на публикацию статей.')
        return status

    def clean(self):
        data = super().clean()
        if sum(upload.size for _, files in self.files.lists() for upload in files) > MAX_UPLOAD_BYTES:
            raise ValidationError('За одно сохранение можно загрузить до 16 МБ фотографий.')
        return data


class PostBlockForm(forms.ModelForm):
    text = forms.CharField(label='Содержимое', strip=False, required=False, widget=forms.Textarea(attrs={'rows': 4}),
                           help_text=PostBlock._meta.get_field('text').help_text)

    class Meta:
        model = PostBlock
        fields = ('kind', 'position', 'text', 'image', 'caption', 'alt_text', 'decorative')

    def clean_text(self):
        text = self.cleaned_data['text'].replace('\r\n', '\n').replace('\r', '\n')
        original = self.initial.get('text', '')
        if text == original.replace('\r\n', '\n').replace('\r', '\n'):
            return original
        return text


class PostBlockFormSet(BaseInlineFormSet):
    def clean(self):
        if any(self.errors):
            return
        # A manipulated management form must not hide or duplicate saved rows.
        expected = {block.pk for block in self.get_queryset()}
        submitted = [form.instance.pk for form in self.initial_forms]
        id_field = self.model._meta.pk.name
        if (len(submitted) != len(expected) or set(submitted) != expected
                or any(form.cleaned_data.get(id_field) for form in self.extra_forms)):
            raise ValidationError('Состав блоков изменился. Переоткройте статью и повторите правку.')

        blocks = [form for form in self.forms if form.cleaned_data and not self._should_delete_form(form)]
        if self.instance.status == Post.Status.PUBLISHED and not blocks:
            raise ValidationError('Добавьте хотя бы один блок, чтобы сохранить опубликованную статью.')
        images = int(bool(self.instance.cover or self.instance.legacy_image_url))
        images += sum(form.cleaned_data['kind'] == PostBlock.Kind.IMAGE for form in blocks)
        if images > MAX_ARTICLE_IMAGES:
            raise ValidationError(f'В статье может быть до {MAX_ARTICLE_IMAGES} фотографий с учётом обложки.')
        super().clean()


class CommentForm(forms.Form):
    comment_text = forms.CharField(
        label='Оставить комментарий', max_length=MAX_COMMENT_LENGTH,
        widget=forms.Textarea(attrs={'class': 'fw-input', 'rows': 5}),
    )
