from django.shortcuts import render


def csrf_failure(request, reason=''):
    return render(request, '403.html', {'csrf_failure': True}, status=403)

def main_page_view(request):
    return render(request, 'main_page.html')
