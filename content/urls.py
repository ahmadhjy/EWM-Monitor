from django.urls import path

from . import market_views, views


urlpatterns = [
    path("", views.home, name="home"),
    path("search/", views.search, name="search"),
    path("contact-us/", views.contact, name="contact"),
    path("newsletter/subscribe/", views.newsletter_subscribe, name="newsletter_subscribe"),
    path("rates/", market_views.rates, name="market_rates"),
    path("rates/quotes/", market_views.rates_quotes, name="market_quotes"),
    path("rates/<slug:group>/", market_views.rates, name="market_group"),
    path("rates/<slug:group>/<slug:slug>/", market_views.instrument, name="market_instrument"),
    path("rates/<slug:group>/<slug:slug>/chart/", market_views.market_chart, name="market_chart"),
    path("economic-calendar/", market_views.calendar, name="market_calendar"),
    path("<slug:slug>/", views.content_detail, name="content_detail"),
]
