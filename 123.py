
"""
Анализ выгрузки сервиса подписок: три гипотезы.
1. Мультиаккаунты для повторного триала.
2. Триал -> покупка: сколько конвертится и за сколько дней.
3. Лимиты трафика на бесплатном тарифе (косвенно, по логу подключений).
"""
import pandas as pd
import numpy as np

# Курс нужен, чтобы понимать, что 249 рублей в orders и 4.49 USD в product —
# это про одно и то же. RUB/USD = 90 на дату выгрузки.
rates = pd.read_csv('currency_rates.csv', sep=';', encoding='utf-8-sig', header=None,
                    names=['country_code', 'currency_code', 'rate_per_usd', 'updated_at'])
rub_per_usd = pd.to_numeric(rates.loc[rates.currency_code == 'RUB', 'rate_per_usd']).iloc[0]

# Справочник тарифов. Basic бесплатный, остальные платные.
# Сразу считаем цену в рублях, чтобы потом сравнивать с orders.amount.
products = pd.read_csv('product.csv', sep=';', encoding='utf-8-sig', header=None,
                       names=['id', 'name', 'gradient', 'limit_id', 'image_url', 'tap_url',
                              'created_at', 'amount', 'currency'],
                       usecols=['id', 'name', 'amount', 'currency'])
products['amount'] = pd.to_numeric(products.amount.astype(str).str.strip('"'), errors='coerce')
products['amount_rub'] = products.amount * rub_per_usd
prod_name = dict(zip(products.id, products.name))

# Заказы. Это ядро анализа: тут и триалы, и платные покупки, и статусы.
# amount иногда приходит в кавычках — снимаем их перед to_numeric.
orders = pd.read_csv('orders.csv', sep=';', encoding='utf-8-sig', header=None,
                     names=['id', 'user_id', 'product_id', 'amount', 'status', 'created_at',
                            'updated_at', 'pre_payment', 'trial', 'period_id', 'provider_id'])
orders['user_id'] = pd.to_numeric(orders.user_id, errors='coerce')
orders['amount'] = pd.to_numeric(orders.amount.astype(str).str.strip('"'), errors='coerce')
orders['created_at'] = pd.to_datetime(orders.created_at, errors='coerce', utc=True)
orders['product_name'] = orders.product_id.map(prod_name)

# Пользователи. В файле 23 колонки, но нам нужны только id, email,
# trial_flag и created_at. Берём по индексам, чтобы не зависеть от числа колонок:
# 0 = id, 2 = email, 4 = trial_flag, 5 = created_at.
users = pd.read_csv('users.csv', sep=';', encoding='utf-8-sig', header=None,
                    usecols=[0, 2, 4, 5], low_memory=False)
users.columns = ['id', 'email', 'trial_flag', 'created_at']
users['id'] = pd.to_numeric(users.id, errors='coerce')
users['created_at'] = pd.to_datetime(users.created_at, errors='coerce', utc=True)
users['domain'] = users.email.astype(str).str.split('@').str[-1].str.lower().str.strip()

# Привязки к внешним аккаунтам. Здесь только Yandex, но именно по account_id
# можно поймать мультиаккаунт: один Yandex на несколько user_id.
ext = pd.read_csv('external_accounts.csv', sep=';', encoding='utf-8-sig', header=None,
                  names=['id', 'account_id', 'service_name', 'user_id', 'created_at', 'raw_info'])
ext['user_id'] = pd.to_numeric(ext.user_id, errors='coerce')
ext['account_id'] = ext.account_id.astype(str).str.strip('"').str.strip()
ext['created_at'] = pd.to_datetime(ext.created_at, errors='coerce', utc=True)

# Разделяем заказы на триальные и платные. Это пригодится во всех гипотезах.
# Платные отсекаем по сумме > 100 руб, чтобы не ловить тестовые 1.00 и 3.90.
trial_orders = orders[(orders.trial == 't') & (orders.status == 'paid')]
paid_orders  = orders[(orders.trial == 'f') & (orders.status == 'paid') & (orders.amount > 100)]

print("Курс: 1 USD =", rub_per_usd, "RUB")
print("\nТарифы:")
print(products[['id', 'name', 'amount', 'amount_rub']].to_string(index=False))

print("\nВсего заказов:", len(orders))
print(orders.status.value_counts().to_string())
print("Триальных:", (orders.trial == 't').sum(), "| платных:", (orders.trial == 'f').sum())


# Гипотеза 1: мультиаккаунты.
# Основной сигнал — один Yandex-аккаунт на нескольких пользователей.
# Обратный случай (один пользователь, несколько Yandex) тоже смотрим,
# но он скорее про смену провайдера входа, чем про обход триала.

acc_to_users = ext.groupby('account_id')['user_id'].nunique().reset_index(name='n_users')
multi_acc = acc_to_users[acc_to_users.n_users > 1].sort_values('n_users', ascending=False)
print("\nГипотеза 1: мультиаккаунты")
print("Yandex-аккаунтов с >1 user_id:", len(multi_acc))
if len(multi_acc):
    print(multi_acc.head(20).to_string(index=False))
    suspect_users = set(ext[ext.account_id.isin(multi_acc.account_id)].user_id)
    print("Из этих user_id брали триал:",
          trial_orders[trial_orders.user_id.isin(suspect_users)].user_id.nunique())
    print("Из них купили платно:",
          paid_orders[paid_orders.user_id.isin(suspect_users)].user_id.nunique())

user_to_acc = ext.groupby('user_id')['account_id'].nunique().reset_index(name='n_acc')
multi_user = user_to_acc[user_to_acc.n_acc > 1].sort_values('n_acc', ascending=False)
print("\nПользователей с >1 Yandex-аккаунтом:", len(multi_user))
if len(multi_user):
    print(multi_user.head(10).to_string(index=False))

# Триал-карусель: один и тот же user_id берёт триал больше одного раза.
trial_cnt = trial_orders.groupby('user_id').size().sort_values(ascending=False)
print("\nПользователей с >1 триалом:", (trial_cnt > 1).sum())
if (trial_cnt > 1).sum():
    print(trial_cnt[trial_cnt > 1].head(10).to_string())

# Временные почты. Если домен из списка — это явный признак
# нежелания светить основной email. Смотрим, берут ли они триал и покупают ли.
temp_domains = ['gufum.com', 'tempmailto.org', 'tempmaito.org', 'temp-mails.org',
                'vwhins.com', 'temp-mail.org', 'mailinator.com', '10minutemail.com']
users['is_temp'] = users.domain.isin(temp_domains)
temp_ids = set(users[users.is_temp].id)
print("\nПользователей на временных почтах:", len(temp_ids))
if temp_ids:
    print("Из них брали триал:",
          trial_orders[trial_orders.user_id.isin(temp_ids)].user_id.nunique())
    print("Из них купили платно:",
          paid_orders[paid_orders.user_id.isin(temp_ids)].user_id.nunique())
print("Топ-5 доменов (для проверки парсинга email):")
print(users.domain.value_counts().head(5).to_string())

# Устройства. Тут тонкий момент: на Android в device_identifier часто лежит
# версия прошивки (BP2A., UP1A., TKQ1. и т.п.), а не уникальный ID.
# Отсеиваем всё, что похоже на версию Android, иначе получим тысячи ложных
# «устройств» с одинаковым именем.
try:
    dev = pd.read_csv('devices.csv', sep=';', encoding='utf-8-sig', header=None,
                      names=['id', 'user_id', 'device_identifier', 'device_name', 'client_type',
                             'os', 'last_seen', 'in_sub', 'brand', 'fcm', 'hms', 'push_updated'],
                      usecols=['id', 'user_id', 'device_identifier', 'in_sub', 'brand', 'os'],
                      low_memory=False)
    dev['user_id'] = pd.to_numeric(dev.user_id, errors='coerce')
    dev['device_identifier'] = dev.device_identifier.astype(str).str.strip('"').str.strip()
    android_ver = dev.device_identifier.str.match(r'^[A-Z]{2,4}\d[A-Z]?\.', case=False)
    valid = dev[~android_ver & ~dev.device_identifier.isin(['', ';', 'nan'])]
    multi_dev = valid.groupby('device_identifier')['user_id'].nunique().reset_index(name='n')
    multi_dev = multi_dev[multi_dev.n > 1].sort_values('n', ascending=False)
    print("\nУстройств с >1 аккаунтом (после отсева версий Android):", len(multi_dev))
    if len(multi_dev):
        print(multi_dev.head(15).to_string(index=False))
        sus_dev = set(valid[valid.device_identifier.isin(multi_dev.device_identifier)].user_id)
        print("Аккаунтов на них:", len(sus_dev))
        print("Из них брали триал:",
              trial_orders[trial_orders.user_id.isin(sus_dev)].user_id.nunique())
except FileNotFoundError:
    print("\ndevices.csv не найден, пропускаем")


# Гипотеза 2: триал -> покупка.
# Для каждого пользователя берём первый триал и первую платную покупку.
# Разница дат — сколько он жил на триале до покупки.
# Отдельно считаем тех, кто купил без триала вообще.

first_trial = trial_orders.groupby('user_id')['created_at'].min().rename('trial_at')
first_paid  = paid_orders.groupby('user_id')['created_at'].min().rename('paid_at')
g = pd.concat([first_trial, first_paid], axis=1)
g['days'] = (g.paid_at - g.trial_at).dt.total_seconds() / 86400

print("\nГипотеза 2: триал -> покупка")
print("Пользователей с триалом:", len(first_trial))
print("Купили после триала:", g.paid_at.notna().sum(),
      f"({g.paid_at.notna().mean():.1%})")
print("Не купили:", g.paid_at.isna().sum())
if g.paid_at.notna().sum():
    print("Медиана дней триал->покупка:", round(g.days.dropna().median(), 1))
    print("p90:", round(g.days.dropna().quantile(0.9), 1),
          "| p99:", round(g.days.dropna().quantile(0.99), 1))

paid_users  = set(first_paid.dropna().index)
trial_users = set(first_trial.index)
paid_no_trial = paid_users - trial_users
if paid_users:
    print("Купили без триала:", len(paid_no_trial),
          f"({len(paid_no_trial) / len(paid_users):.1%} платных)")


# Гипотеза 3: лимиты трафика.
# Прямых данных о трафике в выгрузке нет: в логе только факт подключения,
# без байтов. Поэтому смотрим косвенно: кто подключается, как часто,
# есть ли подписка. Для честного ответа про лимиты нужна отдельная выгрузка.

try:
    conn = pd.read_csv('proxy_user_connection_logs.csv', sep=';', encoding='utf-8-sig',
                       header=None, names=['id', 'user_id', 'node_id', 'subscribe_id', 'created_at'],
                       low_memory=False)
    conn['user_id'] = pd.to_numeric(conn.user_id, errors='coerce')
    conn['created_at'] = pd.to_datetime(conn.created_at, errors='coerce', utc=True)
    conn['date'] = conn.created_at.dt.date

    daily = conn.groupby('date').agg(connections=('id', 'count'),
                                     unique_users=('user_id', 'nunique')).reset_index()
    print("\nГипотеза 3: лимиты трафика (косвенно)")
    print("Подключения по дням (первые 3 и последние 3):")
    print(pd.concat([daily.head(3), daily.tail(3)]).to_string(index=False))

    per_user = conn.groupby('user_id').size()
    print("\nМедиана подключений на пользователя:", int(per_user.median()),
          "| p90:", int(per_user.quantile(0.9)),
          "| p99:", int(per_user.quantile(0.99)),
          "| max:", int(per_user.max()))

    conn['has_sub'] = (conn.subscribe_id.notna() &
                       (conn.subscribe_id.astype(str) != '') &
                       (conn.subscribe_id.astype(str) != 'nan'))
    print("С подпиской:", conn.has_sub.sum(), f"({conn.has_sub.mean():.1%})",
          "| без:", (~conn.has_sub).sum(), f"({(~conn.has_sub).mean():.1%})")
except FileNotFoundError:
    print("proxy_user_connection_logs.csv не найден")


# Смотрим то, что не входило в гипотезы, но бросается в глаза:
# высокая доля failed, быстрые повторы после отказа, тестовые суммы,
# крупные заказы. Это повод для разговора с биллингом и безопасностью,
# а не для продуктовых решений.

print("\nДополнительно: аномалии платежей")

test = orders[orders.amount.isin([1.00, 3.90])]
print("Заказов на тестовые суммы (1.00 / 3.90):", len(test),
      "| из них paid:", (test.status == 'paid').sum())

big = orders[orders.amount > 1000]
print("Заказов больше 1000 руб:", len(big))
if len(big):
    print(big[['user_id', 'product_name', 'amount', 'status', 'period_id']]
          .head(15).to_string(index=False))

# Быстрый retry: смотрим предыдущий статус у того же пользователя
# и сколько секунд прошло. Если failed и меньше двух минут — это шторм повторов.
o = orders.sort_values(['user_id', 'created_at']).copy()
o['prev_status'] = o.groupby('user_id')['status'].shift()
o['prev_ts'] = o.groupby('user_id')['created_at'].shift()
o['gap_s'] = (o.created_at - o.prev_ts).dt.total_seconds()
retry = o[(o.prev_status == 'failed') & (o.gap_s < 120)]
print("Быстрых повторов после failed (<2 мин):", len(retry))

failed = orders[orders.status == 'failed']
print("Всего failed:", len(failed), f"({len(failed) / len(orders):.1%})")
print("Pending:", (orders.status == 'pending').sum(),
      f"({(orders.status == 'pending').mean():.1%})")