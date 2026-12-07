from pathlib import Path

from django.contrib.auth.decorators import login_required
from django.db.models import Count, F
from django.http import FileResponse, HttpResponseNotFound
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe
from django.views.generic import DetailView, ListView

from .forms import CommentForm
from .images import IMAGE_TYPES, PRIVATE_NAME
from .models import Post, PostBlock


def published_posts():
    return Post.objects.filter(status=Post.Status.PUBLISHED)


class PostListView(ListView):
    model = Post
    template_name = 'blog_app/post_list.html'
    context_object_name = 'posts'
    paginate_by = 10

    def get_queryset(self):
        return published_posts().defer('text').annotate(comments_count=Count('comments')).order_by('-published_at', '-pk')


def article_context(post, form):
    return {
        'post': post,
        'comments': post.comments.select_related('user').order_by('-time_in', '-pk'),
        'comment_form': form,
    }


class PostDetailView(DetailView):
    template_name = 'blog_app/post_detail.html'

    def get_queryset(self):
        return published_posts().prefetch_related('blocks')

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        session_key = f'viewed_post_{self.object.pk}'
        if request.method == 'GET' and not request.session.get(session_key):
            Post.objects.filter(pk=self.object.pk).update(views=F('views') + 1)
            self.object.views += 1
            request.session[session_key] = True
        return self.render_to_response(article_context(self.object, CommentForm()))


@require_POST
@login_required
def create_comment_view(request, pk):
    post = get_object_or_404(published_posts().prefetch_related('blocks'), pk=pk)
    form = CommentForm(request.POST)
    if not form.is_valid():
        return render(request, PostDetailView.template_name, article_context(post, form), status=400)
    post.comments.create(user=request.user, text=form.cleaned_data['comment_text'])
    return redirect('post_detail', pk=pk)


@never_cache
@require_safe
def blog_image(request, pk, block_pk=None):
    user = request.user
    may_view_drafts = user.is_active and user.is_staff and (
        user.has_perm('blog_app.view_post') or user.has_perm('blog_app.change_post')
    )
    posts = Post.objects.all() if may_view_drafts else published_posts()
    post = posts.only('cover').filter(pk=pk).first()
    if post is None:
        return HttpResponseNotFound()

    if block_pk is None:
        image = post.cover
    else:
        block = PostBlock.objects.only('image').filter(pk=block_pk, post_id=pk, kind=PostBlock.Kind.IMAGE).first()
        image = block.image if block else None
    if not image or not PRIVATE_NAME.fullmatch(image.name):
        return HttpResponseNotFound()

    root = Path(image.storage.location)
    try:
        candidate = root / image.name
        path = candidate.resolve(strict=True)
        if path != candidate:
            return HttpResponseNotFound()
        file = path.open('rb')
    except (OSError, RuntimeError):
        return HttpResponseNotFound()
    response = FileResponse(file, content_type=IMAGE_TYPES[Path(image.name).suffix], filename=image.name)
    response['X-Content-Type-Options'] = 'nosniff'
    return response
