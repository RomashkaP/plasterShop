from django.urls import path

from .views import PostDetailView, PostListView, blog_image, create_comment_view


urlpatterns = [
    path('post_list/', PostListView.as_view(), name='post_list'),
    path('post_list/<int:pk>/', PostDetailView.as_view(), name='post_detail'),
    path('post_list/<int:pk>/comment/', create_comment_view, name='comment_create'),
    path('post_list/<int:pk>/cover/', blog_image, name='blog_cover'),
    path('post_list/<int:pk>/images/<int:block_pk>/', blog_image, name='blog_block_image'),
]
