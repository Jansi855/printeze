def analytics_page(request):
    return {'analytics_page': getattr(request, 'analytics_page', None)}
