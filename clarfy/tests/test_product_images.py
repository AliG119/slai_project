from app.ui.api import app, agent
from fastapi.testclient import TestClient

client = TestClient(app)
OID = "TB2026102200101"


def test_catalog_photo_is_served_only_for_owned_order():
    orders = client.get('/api/demo/orders?user_id=U1001').json()['orders']
    order = next(o for o in orders if o['order_id'] == OID)
    assert order['title'] == '云朵无线降噪耳机'
    assert order['spec']
    image = client.get(order['product_image'])
    assert image.status_code == 200
    assert image.headers['content-type'] == 'image/jpeg'
    assert client.get(f'/api/demo/orders/{OID}/product-image?user_id=U1002').status_code == 404
    assert client.get('/api/demo/orders/unknown/product-image?user_id=U1001').status_code == 404


def test_catalog_photos_are_not_evidence():
    for user_id in agent.orders.user_ids():
        for order in agent.orders.orders_of_user(user_id):
            assert order['product_reference']['file'] == 'product.jpg'
            evidence = agent.evidence.for_order(user_id, order['order_id'])
            assert all(record['evidence_id'] != 'product.jpg' for record in evidence)
