"""Wait for the requested search response AND its rendered result, never stale rows."""
from urllib.parse import parse_qs, urlsplit


def search_products(page, term, expected_ids, *, total=None, advance=None):
    def matches(response):
        parts = urlsplit(response.url)
        return (parts.path.endswith('/admin/products')
                and response.request.method == 'GET'
                and parse_qs(parts.query, keep_blank_values=True).get('q') == [term])

    with page.expect_response(matches) as pending:
        page.locator('#product-search').fill(term)
        if advance:
            advance()
    response = pending.value
    assert response.status == 200, f'Search HTTP {response.status}'
    body = response.json()
    assert body['total'] == (len(expected_ids) if total is None else total), body['total']
    assert [p['id'] for p in body['items']] == expected_ids
    page.wait_for_function("""({ids,total}) => {
      const results = document.querySelector('#pv-results');
      const actual = [...results.querySelectorAll('[data-edit]')].map(e => Number(e.dataset.edit));
      return results.getAttribute('aria-busy') === 'false'
        && JSON.stringify(actual) === JSON.stringify(ids)
        && document.querySelector('#product-search-count').textContent.endsWith(`/ ${total} sản phẩm`);
    }""", arg={'ids': expected_ids, 'total': body['total']})
    return body
