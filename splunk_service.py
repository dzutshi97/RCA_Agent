import logging
import time

import splunklib.client as client
import splunklib.results as results


from app.service.config import get_settings_for_env


logger = logging.getLogger(__name__)


class SplunkService:
    """
    SplunkService is a class that provides methods to interact with a Splunk instance.
    It includes methods to search for events and retrieve the latest events from a specified index.
    """


def create_connection(server:str):
    logger.info("Connecting to Splunk.")
    
    # Get settings from config
    settings = get_settings_for_env()

    if server == "ip":
        host: str = ""
        username = ""
        password = ""
    elif server == "":
        #host:str = ""
        host: str = ""
        username = ""
        password = ""
    else:
        raise ValueError(f"Unknown server type: {server}")

    logger.info(f"host: {host}")
    connection = client.connect(
        host=host,
        port=443,
        username=username,
        password=password,
    )
    logger.info("Successfully connected to Splunk.")
    return connection

def perform_search(query,conn):
    results_list = []
    # Note: Time range should be in the query string itself (earliest=-24h latest=now)
    # Using blocking mode for faster, more efficient execution
    kwargs_export = {
        "exec_mode": "blocking",  # Blocks until search completes - more efficient than polling
        "earliest_time": "-4d",  # Time range: last 1 hour
        "latest_time": "now",
    }
    logger.info(f"search_string: {query}")
    job = conn.jobs.create(query, **kwargs_export)
    
    # In blocking mode, job completes before returning, so we can directly read results
    logger.info("Job completed, reading results...")
    
    # Reading and handling the results
    reader = results.ResultsReader(job.results())
    for item in reader:
        if isinstance(item, dict):
            results_list.append(item)
    job.cancel()
    logger.info(f"Splunk result received: {len(results_list)}")
    logger.info("-----------------------------------------------------------")
    logger.info(f"Results: {results_list}")
    logger.info("-----------------------------------------------------------")
    return results_list


def get_publication_query(core_service):
    return   """
        search index= iks kubernetes_namespace="billingcomm-publication-*" "ProductPublicationRequestDetail entity in Update method *" *pricelist-* OR "*/pricelist/pricelist*"   OR priceListId!=null OR priceListEntryId!=null
        | rex field=_raw "productPublicationRequest=ProductPublicationRequestEntity{(?<ProductPublicationRequestEntity>.+?)}, gtmItemId=(?<gtmItemId>.+?), priceListId=(?<priceListId>.+?), promotionId=(?<promotionId>.+?), promotionEntryId=(?<promotionEntryId>.+?), priceListEntryId=(?<priceListEntryId>.+?), publicationRequestNumber=(?<publicationRequestNumber>.+?), spokeSystemCode=(?<spokeSystemCode>.+?), spokeEnvironmentCode=(?<spokeEnvironmentCode>.+?), status=(?<status>.+?), statusMessage=(?<statusMessage>.+?), gtmItemNumber=(?<gtmItemNumber>.+?), priceListNumber=(?<priceListNumber>.+?), promotionNumber=(?<promotionNumber>.+?), promotionEntryNumber=(?<promotionEntryNumber>.+?), priceListEntryNumber=(?<priceListEntryNumber>.+?), transitionId=(?<transitionId>.+?), transitionNumber=(?<transitionNumber>.+?), pricingSegmentId=(?<pricingSegmentId>.+?), pricingSegmentName=(?<pricingSegmentName>.+?), gtmItemComponentNumber=(?<gtmItemComponentNumber>.+?), itemMasterNumber=(?<itemMasterNumber>.+?), validationStatus=(?<validationStatus>.+?), validationReport=(?<validationReport>.+?), billingPlatform=(?<billingPlatform>.+?)"
        | search status=PUBLICATION_FAILED
        | dedup publicationRequestNumber, spokeSystemCode, spokeEnvironmentCode, gtmItemNumber, priceListNumber, priceListEntryNumber, promotionNumber, promotionEntryNumber
        | table publicationRequestNumber , spokeSystemCode, spokeEnvironmentCode, priceListNumber, priceListEntryNumber, promotionNumber, promotionEntryNumber
        """


def get_error_query(core_service,publication_request_number):
    return f"""
                search index=iks host=*{core_service}* OR source=*{core_service}* {publication_request_number} (ERROR OR exception)
                | where match(_raw, "at\s+[^:]+:\d+\)")
                | rex field=_raw "(?<ExtractedFileName>[^\s:]+\.[a-zA-Z]{1, 4}):(?<LineNumber>\d+)\)"
                | eval FileName="com.intuit.v4.billingcomm.prodconfig.pricelistapp"
                | rename _raw as full_stack_trace_log
                | table _time, host, source, full_stack_trace_log,tid
                | sort -_time
                | head 1
                """