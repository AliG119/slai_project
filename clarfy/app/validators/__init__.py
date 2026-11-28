from . import query_order, query_logistics, check_after_sale, create_after_sale, transfer_to_human, assess_damage_images

VALIDATORS = {
    "query_order": query_order,
    "query_logistics": query_logistics,
    "check_after_sale_eligibility": check_after_sale,
    "create_after_sale_ticket": create_after_sale,
    "transfer_to_human": transfer_to_human,
    "assess_damage_images": assess_damage_images,
}
