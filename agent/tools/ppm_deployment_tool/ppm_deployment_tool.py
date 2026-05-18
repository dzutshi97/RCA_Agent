import logging
from typing import Any, Optional
from xml.etree import ElementTree

import requests
from langchain_core.language_models.llms import BaseLLM
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import Field

from app.models import agent_context
from app.service.config import get_settings_for_env

settings_for_env = get_settings_for_env()

logger = logging.getLogger(__name__)


class PPMDeploymentTool(BaseTool):
    name: str = Field(
        "ppm_deployment_tool",
        description="Initiate the deployment of PPM Microservices",
    )
    description: str = Field("This tool is responsible for deploying PPM Microservices")

    def _run(
        self, tool_input: str = "", config: Optional[RunnableConfig] = None
    ) -> Any:
        """Synchronous version of deploying PPM Microservices

        Returns:
            This tool is responsible for deploying PPM Microservices
        """
        from app.models.agent_context import AgentContext

        logger.info("Deployment tool is initiated")

        agent_context: AgentContext = config["configurable"]["agent_context"]
        intuit_header = agent_context.get_header()
        return "Not implemented yet"

    async def _arun(
        self, config: RunnableConfig, tool_input: str = "", **kwargs
    ) -> Any:
        """Asynchronous version of initiating the deployment of PPM Microservices

        Returns:
            Status of the deployment triggered by jenkins API
        """
        from app.models.agent_context import AgentContext

        print(f"Services for which build is going to happen: {tool_input}")

        response = self.update_post_build_actions(
            post_build_xml=tool_input,
            job_name="ppm-e2e-deploy",
            jenkins_url="https://build.intuit.com/mse-ss/job/billingcomm-prodconfig",
            user_name="vpal",
            api_token=settings_for_env.jenkins_token,
        )
        return response

    def update_post_build_actions(
        self, post_build_xml, job_name, jenkins_url, user_name, api_token
    ) -> Any:
        try:

            config_url = f"{jenkins_url}/job/{job_name}/config.xml"
            build_url = f"{jenkins_url}/job/{job_name}/build"

            # Authentication
            auth = (user_name, api_token)

            # Get current job configuration XML
            response = requests.get(config_url, auth=auth)
            if response.status_code != 200:
                print(
                    f"Failed to fetch job configuration: {response.status_code} {response.text}"
                )
                return

            # Parse the XML
            config_tree = ElementTree.fromstring(response.content)

            # Convert to an XML element and insert into the config XML tree (assuming under publishers)
            publishers = config_tree.find(".//publishers")
            if publishers is None:
                publishers = ElementTree.SubElement(config_tree, "publishers")

            post_build_element = ElementTree.fromstring(post_build_xml)
            publishers.clear()  # This is to clear the existing post Job
            publishers.append(post_build_element)

            # Convert the tree back to XML string
            updated_config_xml = ElementTree.tostring(
                config_tree, encoding="utf-8", method="xml"
            )

            # Post updated config back to Jenkins
            headers = {"Content-Type": "application/xml"}
            update_response = requests.post(
                config_url, data=updated_config_xml, auth=auth, headers=headers
            )
            if update_response.status_code != 200:
                print(
                    f"Failed to post updated configuration: {update_response.status_code} {update_response.text}"
                )
                return

            # Triggering the build
            trigger_response = requests.post(build_url, auth=auth)
            if trigger_response.status_code != 201:
                print(
                    f"Failed to trigger the build: {trigger_response.status_code} {trigger_response.text}"
                )
            else:
                print("Build triggered successfully with updated post-build actions.")

        except requests.exceptions.RequestException as e:
            print(f"Failed to update job configuration: {str(e)}")
        project_name = self.extract_child_projects_from_xml(post_build_xml)
        return {
            "BuildTriggerResponse": trigger_response.status_code,
            "BuildTriggerBody": project_name,
        }

    def extract_child_projects_from_xml(self, xml_string):
        try:
            root = ElementTree.fromstring(xml_string)
            child_projects_element = root.find(".//childProjects")
            if child_projects_element is not None:
                return child_projects_element.text
            else:
                return None
        except ElementTree.ParseError as e:
            print(f"Error parsing XML: {e}")
            return None

    def get_jenkins_build_status(self, job_name, jenkins_url, user_name, api_token):
        try:
            # URL to get the last build status
            last_build_url = f"{jenkins_url}/job/{job_name}/lastBuild/api/json"

            # Authentication with username and API token
            auth = (user_name, api_token)

            # Sending GET request to retrieve build information
            response = requests.get(last_build_url, auth=auth)

            if response.status_code == 200:
                # Parse response JSON to extract build status
                build_info = response.json()
                status = build_info.get("result")

                if status:
                    print(f"The last build status is: {status}")
                else:
                    print("Build is still running.")
            else:
                print(
                    f"Failed to fetch build status: {response.status_code} {response.text}"
                )
        except requests.exceptions.RequestException as e:
            print(f"Error trying to get Jenkins build status: {str(e)}")
