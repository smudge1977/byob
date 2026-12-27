FROM php:8.3-apache

COPY --from=composer:2 /usr/bin/composer /usr/local/bin/composer

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl libcurl4-openssl-dev libonig-dev libpng-dev libsqlite3-dev libxml2-dev libzip-dev \
    && docker-php-ext-install -j"$(nproc)" curl dom gd mbstring pdo_sqlite zip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /var/www/flarum

RUN curl -fsSL -o /tmp/flarum.tar.gz \
        https://github.com/flarum/installation-packages/raw/main/packages/v2.x/v2.1.0/flarum-v2.1.0-php8.3.tar.gz \
    && echo "6a6c6cf1cb50d2d0266e741fb5a4dd51289b263be11f9835328c3e9652c42a1b  /tmp/flarum.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/flarum.tar.gz -C /var/www/flarum \
    && rm /tmp/flarum.tar.gz \
    && composer require --no-interaction --update-no-dev --no-progress --with-all-dependencies flarum/mcp:2.1.0 flarum/oauth-provider:2.1.0 ekumanov/flarum-ext-markdown-tables:1.0.0 \
    && mkdir -p /opt/byob \
    && cp -a vendor/ekumanov/flarum-ext-markdown-tables /opt/byob/markdown-tables \
    && chown -R www-data:www-data /var/www/flarum \
    && a2enmod rewrite \
    && sed -i 's|/var/www/html|/var/www/flarum/public|g' /etc/apache2/sites-available/000-default.conf \
    && printf '<Directory /var/www/flarum/public>\n    AllowOverride All\n    Require all granted\n</Directory>\n' > /etc/apache2/conf-available/flarum.conf \
    && a2enconf flarum

COPY byob-metrics /opt/byob/run-metrics
COPY install-byob-metrics.sh /opt/byob/install-byob-metrics.sh
