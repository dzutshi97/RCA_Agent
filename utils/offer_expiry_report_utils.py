import json
import logging
import os
from typing import Any, List

from slack_sdk.errors import SlackApiError

from app.adapters.ips_cache_client import IPSCacheClient
from app.models.offer_expiry_report_models.offer_expiry_report_model import (
    CreateOfferExpiryReportRequestPayload,
)
from app.service.config import get_settings_for_env
from app.utils.api_client_utils import execute_get_request, execute_post_request
from app.utils.auth_utils import (
    extract_header_values,
    get_offline_ticket,
    get_userid_and_token_from_authn_header,
)
from app.utils.idps_utils import get_app_secret
from app.utils.slack_client_utils import get_slack_client

logger = logging.getLogger(__name__)

settings_for_env = get_settings_for_env()


def extract_valid_offer_ids(offers):
    offer_ids = []
    if len(offers) != 0:
        for offer in offers:
            if offer.get("promotionEntryNumber") is not None:
                offer_ids.append(offer.get("promotionEntryNumber"))
            elif offer.get("priceListEntryNumber") is not None:
                offer_ids.append(offer.get("priceListEntryNumber"))
    return offer_ids


async def get_offer_expiry_reports(
    headers: dict, offer_ids, offer_expiry_report_number
):
    api_url = f"{settings_for_env.pricelist_api_base_url}{settings_for_env.offer_expiry_report_part_url}"
    if offer_expiry_report_number is None:
        get_offer_expiry_report_url = (
            f"{api_url}?offerId={','.join(str(offer_id) for offer_id in offer_ids)}"
        )
    else:
        get_offer_expiry_report_url = (
            f"{api_url}?offerExpiryReportNumber={offer_expiry_report_number}"
        )

    try:
        response = await execute_get_request(get_offer_expiry_report_url, headers)
        return response, None
    except Exception as e:
        # Handle 404 and other HTTP errors
        if "404" in str(e) or "Not Found" in str(e):
            logger.error(f"404 error: No expiry reports found")
            return [], None
        else:
            logger.error(f"Error fetching offer expiry reports: {e}")
            return [], e


async def create_offer_expiry_report(offers, headers):
    request_payload = create_offer_expiry_report_payload(offers)
    api_url = f"{settings_for_env.pricelist_api_base_url}{settings_for_env.offer_expiry_report_part_url}"
    try:
        response = await execute_post_request(
            url=api_url, headers=headers, body=request_payload
        )
        return response, None
    except Exception as e:
        logger.error(f"Failed to create offer expiry report: {e}")
        return None, e


def find_offer_not_in_reports(reports, offer_ids):
    expiry_report_offer_ids = [
        offer_detail["offerId"]
        for item in reports
        for offer_detail in item["offerDetails"]
    ]

    # filter out the offers which are not part of any expiry report
    filtered_offer_ids = [
        item for item in offer_ids if item not in expiry_report_offer_ids
    ]

    return filtered_offer_ids


def is_expired_offer(offer):
    offer_object = (
        offer.get("priceListDTO", None) or offer.get("promotionDTO", None) or {}
    )
    if (
        offer_object.get("priceListDTO", {}).get("category", "")
        == "Deep Discount Promotion"
        or (
            offer_object.get("priceListDTO", {}).get("customerSegment", "")
            == "Accountant"
            and offer_object.get("priceListDTO", {}).get("category", "")
            == "Special Promotion"
        )
    ) or (
        offer_object.get("priceListDTO", {}).get("priceTestIndicator", None) is not None
    ):
        return True
    return False


async def get_marketer_config(headers):
    env = os.getenv("APP_ENV", "dev")
    api_url = f"{settings_for_env.config_server_url}/ppmtoolagent-{env}.json"

    try:
        response = await execute_get_request(api_url, headers)
        marketer_config = response.get("marketer_config", {})
        return marketer_config
    except Exception as e:
        logger.error(f"failed to fetch marketer config: {e}")
        return None


async def find_marketer_ids(offer, marketer_config, headers):
    if marketer_config is None:
        return None

    is_bundled_offer = offer.get("isBundle", False)
    product_names = []
    if is_bundled_offer:
        component_list = offer.get("priceListEntryComponentDTOList", []) or []
        for component in component_list:
            product_names.append((component["productName"] or ""))
    else:
        product_names.append((offer.get("productName") or ""))
    region = (
        offer.get("priceListDTO", {}).get("region", "")
        if offer.get("priceListDTO", None) is not None
        else offer.get("promotionDTO", {}).get("region", "")
    ).upper()

    customer_segment = (
        offer.get("priceListDTO", {}).get("customerSegment", "")
        if offer.get("priceListDTO", None) is not None
        else offer.get("promotionDTO", {}).get("customerSegment", "")
    ).upper()
    extended_customer_segment = (
        offer.get("priceListDTO", {}).get("extendedCustomerSegment", "")
        if offer.get("priceListDTO", None) is not None
        else offer.get("promotionDTO", {}).get("extendedCustomerSegment", "")
    ).upper()

    sales_channel = (
        offer.get("priceListDTO", {}).get("salesChannel", "")
        if offer.get("priceListDTO", None) is not None
        else offer.get("promotionDTO", {}).get("salesChannel", "")
    ).upper()

    extended_sales_channel = (
        offer.get("priceListDTO", {}).get("extendedSalesChannel", "")
        if offer.get("priceListDTO", None) is not None
        else offer.get("promotionDTO", {}).get("extendedSalesChannel", "")
    ).upper()

    marketer_ids = []
    segmentation = f"{customer_segment}_{extended_customer_segment}_{sales_channel}_{extended_sales_channel}"
    for product_name in product_names:
        if product_name and segmentation and region:
            marketer_id = get_safe_segmentation_value(
                marketer_config, region, product_name, segmentation
            )

            if marketer_id:
                marketer_ids.append(marketer_id)
    return marketer_ids


async def group_offers(offers, offer_ids_not_in_reports, headers):
    expired_offers = []
    offers_to_be_reviewed = []

    marketer_config = await get_marketer_config(headers)

    # group filtered offers in expired and to be reviewed groups
    for offer in offers:
        if (
            offer.get("productName", None) is None
            or offer.get("productName", None) == ""
        ):
            logger.info(
                f"No product name found for offer: {offer.get('priceListEntryNumber', '')}"
            )
            return [], [], "No product name found for offer"
        offer_id = offer.get("priceListEntryNumber", None) or offer.get(
            "promotionEntryNumber", None
        )
        if offer_id in offer_ids_not_in_reports:
            if is_expired_offer(offer):
                expired_offer = offer
                expired_offer["action"] = "expired"
                expired_offers.append(expired_offer)
            else:
                to_be_reviewed_offer = offer
                marketer_ids = await find_marketer_ids(
                    offer, marketer_config, headers=headers
                )
                if len(marketer_ids) != 0:
                    to_be_reviewed_offer["marketerId"] = marketer_ids[0] or None
                else:
                    # Todo: send a response back to user and ask for the marketer_id for the combination of segmentation, product and region
                    to_be_reviewed_offer["marketerId"] = None
                offers_to_be_reviewed.append(to_be_reviewed_offer)

    return expired_offers, offers_to_be_reviewed, None


def create_offer_expiry_report_payload(offers):
    payload = CreateOfferExpiryReportRequestPayload(
        name=offers[0].get("name"),
        offer_details=offers,
    )
    return payload.model_dump(
        by_alias=False,
        exclude_none=True,
    )


async def get_offer_details_from_cache(cache_key, headers):
    ips_cache_client = IPSCacheClient()
    logger.info(f"Got the cache key: {cache_key}")

    # generate offline ticket to access cache
    user_id, *_ = get_userid_and_token_from_authn_header(headers.get("Authorization"))
    tid = headers.get("intuit_tid")
    offline_header = get_offline_ticket(user_id, tid)
    intuit_token, intuit_realmid, intuit_userid, intuit_token_type = (
        extract_header_values(offline_header)
    )
    ips_cache_headers = {
        "Authorization": f"Intuit_IAM_Authentication intuit_appid={settings_for_env.app_id},intuit_app_secret={get_app_secret(settings_for_env.app_secret)},intuit_token={intuit_token}, intuit_token_type={intuit_token_type},intuit_userid={intuit_userid},intuit_realmid={intuit_realmid}",
        "intuit_tid": tid,
        "Content-Type": "application/json",
    }
    field_name: str = "pricing_offers"

    try:
        response_str = await ips_cache_client.hget_from_datastore(
            cache_key, field_name, ips_cache_headers
        )
        logger.info(f"offer details returned from cache: {response_str}")
        return json.loads(response_str)
    except Exception as e:
        logger.error(f"failed to fetch offer details from ips cache: {e}")
        return []


def build_offer_expiry_report_url(offer_expiry_report_number: int | None) -> str:
    """Build and return the Offer Expiry Report URL."""
    if offer_expiry_report_number is None:
        return "Not able to find offerExpiryReport, please retry after sometime"

    api_url = (
        f"{settings_for_env.pricelist_api_base_url.rstrip('/')}/"
        f"{settings_for_env.offer_expiry_report_part_url.lstrip('/')}"
    )

    return f"{api_url}?offerExpiryReportNumber={offer_expiry_report_number}"


def group_marketer_ids(offer_details: List[dict[str, Any]]) -> dict[str, List[str]]:
    """
    Groups marketer IDs based on the unique combination of 'productName' and 'region'
    found in the list of offers.
    Args:
        offer_details: A list of dictionaries, where each dict represents an offer
                       and contains keys like 'productName', 'region', and 'marketerId'.
    Returns:
        A dictionary where keys are 'productName-region' strings and values are a
        list of unique Marketer IDs associated with that group.
    """

    # We use a default dict or similar logic to build the nested groups.
    # We'll use a standard dictionary where the values are sets to ensure uniqueness.

    grouped_marketers: dict[str, set] = {}

    if not offer_details:
        return {}

    for offer in offer_details:
        try:
            # Safely extract mandatory grouping keys
            product_name = offer.get("productName")
            region = offer.get("region")
            marketer_id = offer.get(
                "marketerId"
            )  # Assuming marketerId is present in your offers

            # Skip any entry missing critical grouping data
            if not product_name or not region or not marketer_id:
                logger.warning(
                    f"Skipping offer due to missing required field: Product={product_name}, Region={region}, MarketerID={marketer_id}"
                )
                continue

            # Create a unique string key for the group
            group_key = f"{product_name}-{region}"

            # Initialize the set for the key if it doesn't exist, then add the ID.
            if group_key not in grouped_marketers:
                grouped_marketers[group_key] = set()

            grouped_marketers[group_key].add(marketer_id)

        except Exception as e:
            logger.error(
                f"Error processing offer for marketer grouping: {e}", exc_info=True
            )
            # Continue to the next offer to avoid crashing the whole report

    # Convert the sets back into lists for the final output format
    final_output: dict[str, List[str]] = {
        key: sorted(list(ids))  # Sort the list for consistent output
        for key, ids in grouped_marketers.items()
    }

    return final_output


from typing import Any, Dict, Optional


def get_safe_segmentation_value(
    marketer_config: Dict[str, Any], region: str, product_name: str, segmentation: str
) -> Optional[Any]:
    """
    Performs a safe, deeply nested dictionary lookup, returning None if any key is missing.
    The logic: marketer_config[REGION][PRODUCT][SEGMENTATION]
    """

    # 1. Look up REGION: Use .get() with an empty dict {} as the default value.
    #    This prevents an AttributeError if the region is missing.
    region_data = marketer_config.get(region.upper(), {})

    # Check if we failed at the first step (if region_data is None/empty)
    if not isinstance(region_data, dict):
        return None

    logger.info(
        f"Identified region data from Marketer Config, region_data={region_data}"
    )

    # 2. Look up PRODUCT_NAME: Do the same safe lookup on the result.
    product_data = region_data.get(product_name, {})

    # Check if the product data is actually a dict before drilling further
    if not isinstance(product_data, dict):
        return None

    logger.info(
        f"Identified product data from Marketer Config, product_data={product_data}"
    )

    # 3. Look up SEGMENTATION: The final safe lookup, returning None if not found.
    final_value = product_data.get(segmentation.upper())

    logger.info(
        f"Identified marketer_id={final_value} for the combination of region={region}, product_name={product_name}, and segmentation={segmentation}"
    )

    return final_value


def find_distinct_marketer_ids(offers):
    marketer_ids = set()
    for offer in offers:
        marketer_ids.add(offer["marketerId"])
    return marketer_ids


def send_message_to_user(user_email: str = "", message_text: str = "") -> None:
    """
    Sends the message_text to user if user_slack_id is not None. Throw error if user_slack_id is None.

    Args:
     user_email: user email ID.
     message_text: The message text.
    """
    try:
        slack_client = get_slack_client()
        if slack_client is None:
            raise ValueError("Slack client not available.")
        user_slack_id = get_user_by_email(user_email)
        print(f"user_slack_id: {user_slack_id}")
        if user_slack_id is not None:
            slack_client.chat_postMessage(channel=user_slack_id, text=message_text)
            print(f"Message {message_text} sent to {user_slack_id}")
        else:
            raise ValueError("user_slack_id not found.")
    except ValueError as e:
        print(f"Error: {e}")
    except SlackApiError as e:
        print(f"Error sending message to slack user: {e.response['error']}")


def get_user_by_email(email: str) -> str | None:
    if email != "":
        try:
            slack_client = get_slack_client()
            if slack_client is None:
                raise ValueError("Slack client not available.")
            response = slack_client.users_lookupByEmail(email=email)
            return response["user"]["id"]
        except Exception as e:
            raise ValueError(f"Error finding slack user id by email: {e}")
    else:
        raise ValueError("Email address not found.")


def find_updated_offers(reports: List[dict]) -> List[dict]:
    result = []
    for report in reports:
        report_status = report.get("status", None)
        if report_status != "in_progress":
            return []
        offers = report.get("offerDetails", [])
        for offer in offers:
            offer_status = offer.get("status", None)
            if offer_status == "marketer_reviewed":
                entry = {
                    "offer_id": offer.get("offerId", None),
                    "new_offer_end_date": offer.get("newEndDate", None),
                }
                result.append(entry)
    return result
