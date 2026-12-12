from app.infrastructure.redis.client import create_redis_client, normalize_redis_url


def test_plain_urls_pass_through():
    assert normalize_redis_url("rediss://default:pw@host.upstash.io:6379") == "rediss://default:pw@host.upstash.io:6379"


def test_quotes_and_spaces_are_stripped():
    assert normalize_redis_url('  "rediss://default:pw@h:6379"  ') == "rediss://default:pw@h:6379"


def test_pasted_redis_cli_line_is_reduced_to_a_tls_url():
    line = "redis-cli --tls -u redis://default:pw@host.upstash.io:6379"
    assert normalize_redis_url(line) == "rediss://default:pw@host.upstash.io:6379"


def test_a_rest_url_or_token_is_rejected_without_crashing():
    assert normalize_redis_url("https://host.upstash.io") == ""
    assert create_redis_client("https://host.upstash.io") is None
    assert create_redis_client("") is None
