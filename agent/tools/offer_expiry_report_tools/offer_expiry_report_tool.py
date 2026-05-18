import asyncio
import json
import logging
from typing import Dict, Type

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from app.models.agent_context import AgentContext
from app.models.offer_expiry_report_models.offer_expiry_report_model import (
    OfferExpiryReportToolInput,
    Operations,
)
from app.service.config import get_settings_for_env
from app.utils.api_client_utils import execute_put_request
from app.utils.offer_expiry_report_utils import (
    build_offer_expiry_report_url,
    create_offer_expiry_report,
    extract_valid_offer_ids,
    find_distinct_marketer_ids,
    find_offer_not_in_reports,
    find_updated_offers,
    get_offer_details_from_cache,
    get_offer_expiry_reports,
    group_marketer_ids,
    group_offers,
    send_message_to_user,
)

logger = logging.getLogger(__name__)

settings_for_env = get_settings_for_env()


class OfferExpiryReportTool(BaseTool):
    name: str = Field("offer-expiry-report-tool")
    description: str = Field(
        """
            This tool generates an Offer Expiry Report and must return the result in the following exact textual format:

            "Here is the offer expiry report based on the available details:
            **number_of_expired_offers**: number of entries present in the response with action as 'expired' (case-insensitive)
            **number_of_offers_to_be_reviewed**: number of entries present in the response with action as blank, None, or missing
            **MarketerIDs grouped by product and region**: Group marketerIds by product and region in the format 'product-region : marketerID1, marketerID2'
            please render this for me in immersive format ```json/fetchComponent with template as "OfferExpiryAgentTemplate/defaultTemplate" and subType as "DataGrid"
            [JSON_DATA]```" where [JSON_DATA] is the urlResponse 
        ### Expected behavior:
            - Always end the response with the formatted URL (even if empty) inside triple quotes.

        """
    )
    args_schema: Type[BaseModel] = OfferExpiryReportToolInput

    @staticmethod
    async def _fetch_updated_offers_in_report(
        report_number: str, intuit_headers: Dict[str, str]
    ):
        # fetch offer report
        existing_reports, reports_error = await get_offer_expiry_reports(
            intuit_headers, None, report_number
        )
        if reports_error:
            logger.error(
                f"Failed to fetch offer expiry report with report number {report_number}"
            )
            return f"Failed to fetch offer expiry report with report number {report_number}"
        if len(existing_reports) == 0:
            logger.info(f"No offer expiry report with report number {report_number}")
            return f"No offer expiry report with report number {report_number}"

        offers_updated = find_updated_offers(existing_reports)
        if len(offers_updated) == 0:
            logger.info(
                f"No offers were updated as part of the offer expiry report {report_number}"
            )
            return f"There were no offers updated as part of the offer expiry report {report_number}"

        return f"Here are the offers which were updated by marketer:\n{offers_updated}"

    def _run(self, config: RunnableConfig, **kwargs):
        logger.info(f"{self.name} received input: {kwargs}")
        validated_tool_input = {}

        try:
            validated_tool_input = OfferExpiryReportToolInput(**kwargs)
            validated_tool_input = validated_tool_input.model_dump()
        except Exception as e:
            logger.error(f"failed to validate input: {e}")
            return "Error in input configuration"

        agent_context: AgentContext = config["configurable"]["agent_context"]
        intuit_headers = agent_context.get_header()
        agent_metadata = agent_context.get_metadata()
        operation = validated_tool_input.get("operation", None)

        if operation == Operations.CREATE_REPORT:
            cache_key = validated_tool_input.get("cache_key", None)
            if cache_key is None:
                return "No cache key was provided. Please provide a cache key."

            offer_details_from_cache = asyncio.run(
                get_offer_details_from_cache(cache_key, intuit_headers)
            )

            if offer_details_from_cache is None or len(offer_details_from_cache) == 0:
                logger.info(f"No offers to create a report")
                return "No offer details found for given cache key, please check the cache key."

            logger.info(
                f"Found {len(offer_details_from_cache)} offers to create a report"
            )
            logger.info("Extracting valid offer ids")
            valid_offer_ids = extract_valid_offer_ids(offer_details_from_cache)

            if len(valid_offer_ids) == 0:
                logger.info("No offers with valid offer ids found")
                return "No offers with valid offer ids found"

            logger.info(
                f"Found {len(valid_offer_ids)} valid offer ids: {','.join(valid_offer_ids)}"
            )

            # fetch existing offer expiry report using valid offer ids
            logger.info("Fetching existing offer expiry reports")
            existing_reports, reports_error = asyncio.run(
                get_offer_expiry_reports(intuit_headers, valid_offer_ids, None)
            )

            if reports_error is not None:
                logger.error("Failed to fetch existing offer expiry reports")
                return "Failed to fetch existing offer expiry reports, aborting creation of offer expiry reports"

            offers_ids_to_be_added_to_new_report = find_offer_not_in_reports(
                existing_reports, valid_offer_ids
            )

            if len(offers_ids_to_be_added_to_new_report) == 0:
                logger.info(
                    "All the offers are already part of an existing offer expiry report"
                )
                return "All offers are already part of an existing offer expiry report"

            expired_offers, offers_to_be_reviewed, grouping_error = asyncio.run(
                group_offers(
                    offer_details_from_cache,
                    offers_ids_to_be_added_to_new_report,
                    intuit_headers,
                )
            )
            if grouping_error:
                return f"Failed to create offer expiry report, as {grouping_error}."

            if len(offers_to_be_reviewed) != 0:
                response, error = asyncio.run(
                    create_offer_expiry_report(offers_to_be_reviewed, intuit_headers)
                )
                if error:
                    logger.error(f"Failed to create offer expiry report: {error}")
                    return "Failed to create offer expiry report"

                # after creating report successfully:
                offer_report_number = response.get("offerExpiryReportNumber", "")
                logger.info(f"Created offer expiry report: {offer_report_number}")

                url = build_offer_expiry_report_url(offer_report_number)
                marketer_id_groups = group_marketer_ids(offers_to_be_reviewed)

                url_response_payload = {"url": url, "method": "GET"}

                json_payload_string = json.dumps(url_response_payload)

                text_response = f"""Here is the offer expiry report based on the available details:
                **number_of_expired_offers**: {len(expired_offers)}
                **number_of_offers_to_be_reviewed**: {len(offers_to_be_reviewed)}
                MarketerIDs grouped by product and region : {marketer_id_groups}
                please render this for me in immersive format ```json/fetchComponent with template as "OfferExpiryAgentTemplate/defaultTemplate" and subType as "DataGrid"
                {json_payload_string}```
                Please let me know if you need any further assistance!"""
            else:
                text_response = (
                    "There are no new offers to be added to create a report."
                )

        elif operation == Operations.SUBMIT_FOR_MARKETER_REVIEW:
            report_number = validated_tool_input.get("offer_expiry_report_number", None)
            project_id = agent_metadata.interaction_group_id
            if report_number is None:
                logger.error("No offer expiry report number provided")
                return "No offer expiry report number provided, cannot submit report for review."
            if project_id is None:
                logger.error("No project Id was provided")
                return "No project Id provided, cannot submit report for review."
            project_url = f"{settings_for_env.project_url}/{project_id}"
            api_url = f"{settings_for_env.pricelist_api_base_url}{settings_for_env.offer_expiry_report_part_url}/{report_number}"
            logger.info(f"Submitting offer expiry report: {report_number}, for review")
            payload = {"actionType": "marketer_review"}
            updated_report = {}
            try:
                updated_report = asyncio.run(
                    execute_put_request(api_url, intuit_headers, payload)
                )
            except Exception as e:
                logger.error(f"Failed to update offer expiry report: {e}")
                return "Failed to update offer expiry report"

            distinct_marketer_ids = find_distinct_marketer_ids(
                updated_report.get("offerDetails", [])
            )
            if len(distinct_marketer_ids) == 0:
                logger.info(
                    "No marketer ids found in offer details, cannot send slack notifications"
                )
                return "No marketer ids found in offer details. cannot send slack notifications"

            for marketer_id in distinct_marketer_ids:
                message = f"Hey, Offer expiry agent here! \nThis is the list of offers which needs your review. Please check out the offer report here:\n {project_url}"
                send_message_to_user(marketer_id, message)
            text_response = (
                "Successfully submitted offer expiry report for marketer review"
            )

        elif operation == Operations.FETCH_UPDATED_OFFERS:
            report_number = validated_tool_input.get("offer_expiry_report_number", None)
            text_response = asyncio.run(
                self._fetch_updated_offers_in_report(report_number, intuit_headers)
            )

        else:
            text_response = "Please provide a valid operation"

        return {text_response}
