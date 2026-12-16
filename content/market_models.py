from django.db import models


class MarketQuote(models.Model):
    instrument = models.SlugField(primary_key=True)
    price = models.DecimalField(max_digits=22, decimal_places=8)
    observed_at = models.DateTimeField()


class MarketQuoteSample(models.Model):
    instrument = models.SlugField()
    observed_at = models.DateTimeField(db_index=True)
    price = models.DecimalField(max_digits=22, decimal_places=8)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("instrument", "observed_at"), name="unique_market_quote_sample")]


class MarketBar(models.Model):
    instrument = models.SlugField()
    interval = models.PositiveIntegerField()
    opened_at = models.DateTimeField()
    open = models.DecimalField(max_digits=22, decimal_places=8)
    high = models.DecimalField(max_digits=22, decimal_places=8)
    low = models.DecimalField(max_digits=22, decimal_places=8)
    close = models.DecimalField(max_digits=22, decimal_places=8)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("instrument", "interval", "opened_at"), name="unique_market_bar")]


class EconomicRelease(models.Model):
    source = models.CharField(max_length=16)
    source_id = models.CharField(max_length=160)
    source_url = models.URLField(max_length=500)
    country = models.CharField(max_length=2)
    series = models.SlugField()
    title = models.CharField(max_length=250)
    title_ar = models.CharField(max_length=160, blank=True)
    scheduled_at = models.DateTimeField(db_index=True)
    high_impact = models.BooleanField(default=False)
    actual = models.CharField(max_length=80, blank=True)
    consensus = models.CharField(max_length=80, blank=True)
    previous = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ("scheduled_at", "pk")
        constraints = [models.UniqueConstraint(fields=("source", "source_id"), name="unique_economic_release")]


class MarketInsight(models.Model):
    instrument = models.SlugField()
    event = models.ForeignKey(EconomicRelease, on_delete=models.CASCADE)
    language = models.CharField(max_length=2)
    kind = models.CharField(max_length=10)
    model = models.CharField(max_length=100)
    body = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("instrument", "event", "language", "kind"), name="unique_market_insight")]
