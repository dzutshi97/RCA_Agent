import json
import logging

import httpx

logger = logging.getLogger(__name__)


async def execute_get_request(url: str, headers: dict):
    try:
        async with httpx.AsyncClient(timeout=100) as client:
            logger.debug(f"_execute_get_request headers: {headers}")
            logger.debug(f"_execute_get_request: URL : {url}")
            response = await client.get(url, headers=headers)
            logger.debug(f"_execute_get_request: response : {response}")
            response.raise_for_status()
        return json.loads(response.content)
    except Exception as e:
        logger.error(f"failed to execute get request the url: {url} with error: {e}")
        raise Exception(
            f"failed to execute get request the url: {url} with error: {str(e)}"
        )


async def execute_post_request(url: str, headers: dict, body: dict):
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            logger.debug(f"execute_post_request headers: {headers}")
            logger.debug(f"execute_post_request: URL and body : {url} + {body}")
            response = await client.post(url, json=body, headers=headers)
            logger.debug(f"execute_post_request: response : {response}")
            response.raise_for_status()
        return json.loads(response.content)
    except Exception as e:
        logger.error(f"failed to execute post request the url: {url} with error: {e}")
        raise Exception(
            f"failed to execute post request the url: {url} with error: {e}"
        )


async def execute_put_request(url: str, headers: dict, body: dict):
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            logger.debug(f"execute_put_request headers: {headers}")
            logger.debug(f"execute_put_request: URL and body : {url} + {body}")
            response = await client.put(url, json=body, headers=headers)
            logger.debug(f"execute_put_request: response : {response}")
            response.raise_for_status()
        return json.loads(response.content)
    except Exception as e:
        logger.error(f"failed to execute PUT request the url: {url} with error: {e}")
        raise Exception(f"failed to execute PUT request the url: {url} with error: {e}")
