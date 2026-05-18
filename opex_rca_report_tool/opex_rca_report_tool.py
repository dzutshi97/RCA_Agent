import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from app.service import splunk_service
from app.service.config import get_settings_for_env
from app.service.rca_analyzer_service import RCAAnalyzer

logger = logging.getLogger(__name__)

settings_for_env = get_settings_for_env()


class OpexRcaReportTool(BaseTool):
    name: str = Field("opex-rca-report-tool")
    description: str = Field(
        """
            This tool generates an RCA Report on the various errors occurred in PPM services.
            If an intuit_tid is provided in the input then it generates the RCA report for the tid..Else if the user asked for the errors occurred in a service the agent first fetches the publication errors and the the 5xx errors and generate the collective report
            Get the Publication Errors:
            Step 1: "Get the publication_request_number of errors in the last 48 hours from the t4i splunk"
            Step 2: "Get the stacktrace of the publication_request_number received in step 1 from the t4i splunk"
            Step 3: "Get the github repo of the tid"
            Step 4: "Get the RCA of the error using the LLM call"

            Get 5xx Errors:
            Step 1: "Get the intuit_tid of errors in the last 48 hours from the gateway splunk"
            Step 2: "Get the stacktrace of the intuit_tid received in step 1 from the t4i splunk"
            Step 3: "Get the github repo of the tid"
            Step 4: "Get the RCA of the error using the LLM call"

            Generate the report for the all the error with RCA and stacktrace
            "Here is the opex rca report based on the available details:
            **Service name**: Service name for which the errors are evaluated
            **stacktrace**: stacktrace of the error 
            **splunk_link**: splunk_link for the error  
            **RCA** : RCA for the error occurred
            **Solution** : proposed solution
        ### Expected behavior:
            - Always end the response with the formatted URL (even if empty) inside triple quotes.

        """
    )

    # Initialize RCA Analyzer
    rca_analyzer: RCAAnalyzer = None

    class Config:
        arbitrary_types_allowed = True

    def __init__(self, **data):
        super().__init__(**data)
        object.__setattr__(self, 'rca_analyzer', RCAAnalyzer())

    class OpexRcaReportToolInput(BaseModel):
        """Input schema for OPEX RCA Report Tool"""
        service_name: str = Field(
            description="Service name to analyze (e.g., 'gtm-service', 'product-service')"
        )
        time_range: str = Field(
            default="24h",
            description="Time range for error analysis (e.g., '24h', '7d', '1h')"
        )
        error_threshold: int = Field(
            default=10,
            description="Minimum number of errors to analyze (default: 10)"
        )
        github_org: str = Field(
            default="billingcomm-prodconfig",
            description="GitHub organization (default: billingcomm-prodconfig)"
        )
        intuit_tid: str = Field(
            default="",
            description="Intuit tid for which the RCA report needs to be generated (default: null)"
        )

    def _extract_service_name_from_input(self, tool_input: str) -> str:
        """Extract service name from tool input (GitHub URL or plain text)"""
        import re

        # Try to extract from GitHub URL
        github_pattern = r'https?://github\.intuit\.com/[^/]+/([^/\s\n]+)'
        match = re.search(github_pattern, tool_input)
        if match:
            service_name = match.group(1)
            logger.info(f"✅ Extracted service name from GitHub URL: {service_name}")
            return service_name

        # Try to extract "Service: name" pattern
        service_pattern = r'Service:\s*([^\s\n]+)'
        match = re.search(service_pattern, tool_input, re.IGNORECASE)
        if match:
            service_name = match.group(1)
            logger.info(f"✅ Extracted service name from 'Service:' pattern: {service_name}")
            return service_name

        # Try to extract service name pattern like "pricelist-service", "gtm-service", etc.
        # Look for words containing hyphens that end with "-service" or are standalone service names
        service_name_pattern = r'\b([a-z0-9]+-[a-z0-9-]*(?:service|svc|api))\b'
        match = re.search(service_name_pattern, tool_input, re.IGNORECASE)
        if match:
            service_name = match.group(1).lower()
            logger.info(f"✅ Extracted service name from text: {service_name}")
            return service_name

        # Try to match common PPM service names
        ppm_services = [
            'pricelist-service', 'pricelist', 'gtm-service', 'gtm',
            'publication-service', 'publication', 'product-service', 'product',
            'voucher-service', 'voucher', 'reporting-service', 'reporting',
            'transition-service', 'transitionservice'
        ]

        tool_input_lower = tool_input.lower()
        for service in ppm_services:
            if service in tool_input_lower:
                logger.info(f"✅ Matched PPM service name: {service}")
                return service

        logger.warning("⚠️ Could not extract service name from input")
        return ""
    
    def _extract_tid_from_input(self, tool_input: str) -> str:
        """Extract TID (transaction ID) from tool input
        
        Args:
            tool_input: User's input text
            
        Returns:
            Extracted TID or empty string if not found
        """
        import re
        
        # Try to extract TID patterns
        # Common patterns: "TID: xxx", "tid: xxx", "intuit_tid: xxx", "transaction id: xxx"
        tid_patterns = [
            r'(?:intuit_tid|tid|transaction\s*id)[:=\s]+([a-f0-9\-]{32,})',  # UUID-style TID
            r'(?:intuit_tid|tid|transaction\s*id)[:=\s]+([a-zA-Z0-9\-_]{20,})',  # Generic TID
            r'\b([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})\b',  # UUID pattern
        ]
        
        for pattern in tid_patterns:
            match = re.search(pattern, tool_input, re.IGNORECASE)
            if match:
                tid = match.group(1)
                logger.info(f"✅ Extracted TID from input: {tid}")
                return tid
        
        logger.info("ℹ️ No TID found in input")
        return ""

    async def _arun(
            self,
            config: RunnableConfig,
            service_name: str = "",
            time_range: str = "7d",
            error_threshold: int = 10,
            github_org: str = "billingcomm-prodconfig",
            intuit_tid: str = "",
            tool_input: str = "",
            **kwargs
    ) -> Any:
        """Generate comprehensive RCA report for PPM service errors

        Args:
            service_name: Service name to analyze
            time_range: Time range for error analysis
            error_threshold: Minimum errors to analyze
            github_org: GitHub organization
            intuit_tid: Specific transaction ID to analyze
            tool_input: Raw input from LLM (may contain GitHub URL)

        Returns:
            Formatted RCA report with error analysis and recommendations
        """
        # Extract service name from tool_input if not provided
        if not service_name and tool_input:
            service_name = self._extract_service_name_from_input(tool_input)
        
        # Extract TID from tool_input if not provided
        if not intuit_tid and tool_input:
            intuit_tid = self._extract_tid_from_input(tool_input)

        logger.info(f"🔬 OPEX RCA Report Tool initiated for service: {service_name}, TID: {intuit_tid or 'None'}")

        try:
            from app.models.agent_context import AgentContext

            agent_context: AgentContext = config["configurable"]["agent_context"]
            user_id = getattr(agent_context, 'initiated_by', 'system')

            # Extract Intuit headers for LLM authentication
            intuit_headers = agent_context.get_header()

            # Step 1: Query Splunk for errors
            # If TID is provided, search for that specific TID, otherwise query for all errors
            if intuit_tid:
                logger.info(f"📊 Step 1: Searching for specific TID: {intuit_tid}")
                splunk_errors = await self._query_splunk_by_tid(
                    tid=intuit_tid,
                    service_name=service_name,
                    time_range=time_range
                )
            else:
                logger.info(f"📊 Step 1: Querying Splunk for {service_name} errors in last {time_range}")
                splunk_errors = await self._query_splunk_errors(
                    service_name=service_name,
                    time_range=time_range,
                    error_threshold=error_threshold,
                    user_query=tool_input  # Pass user's prompt for intelligent query building
                )

            if not splunk_errors:
                return {
                    "status": "success",
                    "service_name": service_name,
                    "message": f"No errors found for {service_name} in the last {time_range}" + (f" with TID {intuit_tid}" if intuit_tid else ""),
                    "report": f"✅ No critical errors detected for **{service_name}** in the last {time_range}" + (f" with TID **{intuit_tid}**" if intuit_tid else "") + "."
                }

            # Step 2-5: Analyze each error with RCA tool (with real-time HTML generation)
            logger.info(f"🔍 Step 2-5: Analyzing {len(splunk_errors)} errors with RCA tool")
            rca_results = await self._analyze_errors_with_rca(
                errors=splunk_errors,
                service_name=service_name,
                github_org=github_org,
                intuit_headers=intuit_headers,
                user_id=user_id
            )

            # Generate comprehensive report
            report = self._generate_report(
                service_name=service_name,
                time_range=time_range,
                rca_results=rca_results,
                user_id=user_id
            )

            logger.info(f"✅ OPEX RCA Report generated for {service_name}")
            return report

        except Exception as e:
            logger.error(f"❌ OPEX RCA Report failed: {str(e)}", exc_info=True)
            return {
                "status": "error",
                "service_name": service_name,
                "error": f"RCA Report generation failed: {str(e)}"
            }

    def _extract_query_filters(self, user_query: str) -> Dict[str, Any]:
        """Extract search filters from user's query to build intelligent Splunk queries

        Args:
            user_query: The user's natural language query

        Returns:
            Dictionary with extracted filters (keywords, status codes, etc.)
        """
        filters = {
            "keywords": [],
            "status_codes": [],
            "error_types": []
        }

        if not user_query:
            return filters

        query_lower = user_query.lower()

        # Extract specific keywords
        keyword_mapping = {
            "publication": ["publication", "publish"],
            "validation": ["validation", "validate"],
            "authentication": ["auth", "authentication", "login"],
            "timeout": ["timeout", "timed out"],
            "connection": ["connection", "connect"],
            "null": ["null", "nullpointer"],
            "database": ["database", "db", "sql"]
        }

        for key, terms in keyword_mapping.items():
            if any(term in query_lower for term in terms):
                filters["keywords"].append(key)

        # Extract status codes (e.g., 500, 404, 403)
        import re
        status_codes = re.findall(r'\b([45]\d{2})\b', user_query)
        if status_codes:
            filters["status_codes"] = status_codes

        # Extract error types
        if "exception" in query_lower:
            filters["error_types"].append("Exception")
        if "failure" in query_lower or "fail" in query_lower:
            filters["error_types"].append("fail")

        logger.info(f"🎯 Extracted filters from query: {filters}")
        return filters

    async def _query_splunk_errors(
            self,
            service_name: str,
            time_range: str = "24h",
            error_threshold: int = 10,
            user_query: str = ""
    ) -> List[Dict[str, Any]]:
        """Query Splunk for errors using the splunk_service with intelligent query building

        Args:
            service_name: Service name to query
            time_range: Time range for the query
            error_threshold: Minimum errors to fetch
            user_query: User's natural language query for context-aware search

        Returns:
            List of errors with stack traces
        """
        try:
            # Connect to Splunk
            conn = splunk_service.create_connection("t4i")

            # Extract core service name (e.g., "pricelist" from "billingcomm-prodconfig/pricelist/pricelist-eks/regression")
            core_service = service_name.split('/')[-3] if '/' in service_name else service_name
            logger.info(f"🔍 Using core service name for search: {core_service}")

            # extract_time_range_from_input()

            publication_splunk_query = splunk_service.get_publication_query(core_service)
            results_list = splunk_service.perform_search(publication_splunk_query, conn)

            logger.info(f"📊 publications failed error count : {len(results_list) if results_list else 0}")

            if not results_list:
                logger.warning(f"⚠️ No errors found in Splunk for {service_name} in last {time_range}")
                logger.info(
                    f"💡 Try checking: index=iks (host=*{service_name}* OR source=*{service_name}*) (ERROR OR error OR exception)")
                return []

            # append publication stack_trace in error list
            errors = []
            for result in results_list:
                publication_request_number = result["publicationRequestNumber"]
                error_query = splunk_service.get_error_query(core_service, publication_request_number)
                stack_trace = splunk_service.perform_search(error_query, conn)

                if stack_trace and stack_trace[0]:  # Check if we have valid data
                    # Create a dictionary with both stack trace and TID
                    error_data = {
                        'full_stack_trace_log': stack_trace[0].get('full_stack_trace_log', ''),
                        'tid': stack_trace[0].get('tid', 'N/A')
                    }
                    errors.append(error_data)
                else:
                    logger.info(f"No stack trace found for {publication_request_number}")
                # idx = 0
                # if stack_trace:
                #     # If the list is not empty, it's safe to access the first element
                #     errors[idx].extend([stack_trace[0]['full_stack_trace_log'],stack_trace[0]['tid']])
                #     idx = idx + 1
                # else:
                #     # This block executes if stack_trace is [], None, or an empty string/object
                #     logger.info(f"No stack trace found for {publication_request_number}")

            logger.info(f"✅ Found {len(errors)} errors from Splunk")
            return errors

        except Exception as e:
            logger.error(f"❌ Splunk query failed: {str(e)}", exc_info=True)
            return []
    
    async def _query_splunk_by_tid(
            self,
            tid: str,
            service_name: str = "",
            time_range: str = "24h"
    ) -> List[Dict[str, Any]]:
        """Query Splunk for a specific TID (transaction ID)
        
        Args:
            tid: Transaction ID to search for
            service_name: Optional service name to narrow the search
            time_range: Time range for the query
            
        Returns:
            List with error information for the specific TID
        """
        try:
            # Connect to Splunk
            conn = splunk_service.create_connection("t4i")
            
            # Build query for specific TID
            if service_name:
                core_service = service_name.split('/')[-3] if '/' in service_name else service_name
                tid_query = f"""
                    search index=iks (host=*{core_service}* OR source=*{core_service}*) {tid} (ERROR OR exception)
                    | where match(_raw, "at\\s+[^:]+:\\d+\\)")
                    | rename _raw as full_stack_trace_log
                    | table _time, host, source, full_stack_trace_log, tid
                    | sort -_time
                    | head 1
                """
            else:
                tid_query = f"""
                    search index=iks {tid} (ERROR OR exception)
                    | where match(_raw, "at\\s+[^:]+:\\d+\\)")
                    | rename _raw as full_stack_trace_log
                    | table _time, host, source, full_stack_trace_log, tid
                    | sort -_time
                    | head 1
                """
            
            logger.info(f"🔍 Searching Splunk for TID: {tid}")
            results_list = splunk_service.perform_search(tid_query, conn)
            
            if not results_list:
                logger.warning(f"⚠️ No errors found for TID {tid}")
                return []
            
            # Format the result
            errors = []
            for result in results_list:
                error_data = {
                    'full_stack_trace_log': result.get('full_stack_trace_log', ''),
                    'tid': result.get('tid', tid),  # Use provided TID as fallback
                    'timestamp': result.get('_time', 'N/A'),
                    'host': result.get('host', 'N/A'),
                    'source': result.get('source', 'N/A')
                }
                errors.append(error_data)
            
            logger.info(f"✅ Found error for TID {tid}")
            return errors
            
        except Exception as e:
            logger.error(f"❌ Splunk query for TID failed: {str(e)}", exc_info=True)
            return []

    async def _analyze_errors_with_rca(
            self,
            errors: List[Dict[str, str]],
            service_name: str,
            github_org: str,
            intuit_headers: Dict[str, str],
            user_id: str = "system"
    ) -> List[Dict[str, Any]]:
        """Analyze errors using RCA analyzer with real-time progressive HTML updates

        Args:
            errors: List of errors from Splunk
            service_name: Service name
            github_org: GitHub organization
            intuit_headers: Intuit authentication headers
            user_id: User ID for report

        Returns:
            List of RCA analysis results
        """
        rca_results = []

        # Create progressive HTML file
        project_root = Path(__file__).resolve().parent.parent.parent.parent.parent.parent
        reports_dir = project_root / "rca_reports"
        reports_dir.mkdir(exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_service_name = service_name.replace("/", "_").replace(" ", "_")
        filename = f"rca_report_{safe_service_name}_{timestamp}_progressive.html"
        filepath = reports_dir / filename

        # Initialize progressive HTML with header
        self._init_progressive_html(filepath, service_name, user_id, len(errors))

        logger.info(f"📄 Progressive HTML report started: {filepath}")
        logger.info(f"🌐 View in browser: file://{filepath}")

        for idx, error in enumerate(errors, 1):
            try:
                # Construct GitHub URL
                github_url = f"https://github.intuit.com/{github_org}/{service_name}"

                logger.info(f"🔬 Analyzing error : {error['tid']}")

                # Use RCA Analyzer to get root cause
                rca_analysis = await self.rca_analyzer.analyze_stack_trace(
                    stack_trace=error["full_stack_trace_log"],
                    github_repo_url=github_url,
                    additional_context=f"TID: {error['tid']}, Service: {service_name}",
                    intuit_headers=intuit_headers
                )

                # Combine error info with RCA
                result = {
                    **error,
                    "rca_analysis": rca_analysis,
                    "github_url": github_url
                }
                rca_results.append(result)

                # Append this RCA to the progressive HTML file
                self._append_rca_to_html(filepath, result, idx)

                logger.info(f"✅ RCA  completed for {error['tid']}")
                logger.info(f"   📋 Root Cause: {rca_analysis.get('root_cause', 'N/A')[:100]}...")

            except Exception as e:
                logger.error(f"❌ RCA failed for {error['tid']}: {str(e)}")
                # Add error with failed RCA
                result = {
                    **error,
                    "rca_analysis": {
                        "status": "error",
                        "error": str(e)
                    },
                    "github_url": github_url
                }
                rca_results.append(result)

                # Append failed RCA to HTML
                self._append_rca_to_html(filepath, result, idx)

        # Finalize progressive HTML
        self._finalize_progressive_html(filepath, len(rca_results))

        return rca_results

    def _init_progressive_html(self, filepath: Path, service_name: str, user_id: str, total_errors: int):
        """Initialize progressive HTML file with header and styling"""
        html_header = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="refresh" content="10">
    <title>RCA Report - {service_name}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{ 
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
            background: linear-gradient(135deg, #0f2027 0%, #203a43 50%, #2c5364 100%);
            padding: 20px;
            min-height: 100vh;
        }}
        .container {{ max-width: 1400px; margin: 0 auto; }}
        .header {{ 
            background: linear-gradient(135deg, #1a2a35 0%, #2d4558 100%);
            border-radius: 16px;
            padding: 40px;
            margin-bottom: 30px;
            box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3);
            border: 1px solid rgba(100, 149, 237, 0.1);
        }}
        .header h1 {{ 
            color: #64B5F6;
            font-size: 36px;
            margin-bottom: 20px;
            text-shadow: 0 2px 4px rgba(0, 0, 0, 0.3);
            font-weight: 600;
        }}
        .stats {{ 
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
            gap: 20px;
            margin-top: 25px;
        }}
        .stat {{ 
            background: rgba(30, 50, 70, 0.6);
            backdrop-filter: blur(10px);
            padding: 20px;
            border-radius: 12px;
            border: 1px solid rgba(100, 149, 237, 0.2);
            transition: all 0.3s ease;
        }}
        .stat:hover {{ 
            transform: translateY(-3px);
            border-color: rgba(100, 149, 237, 0.5);
            box-shadow: 0 4px 16px rgba(100, 149, 237, 0.2);
        }}
        .stat-label {{ 
            color: #90CAF9;
            font-size: 13px;
            text-transform: uppercase;
            letter-spacing: 1px;
            font-weight: 500;
        }}
        .stat-value {{ 
            color: #E3F2FD;
            font-size: 28px;
            font-weight: 700;
            margin-top: 8px;
        }}
        .error-card {{ 
            background: linear-gradient(145deg, #1e3a4c 0%, #243b4e 100%);
            border-radius: 16px;
            padding: 30px;
            margin-bottom: 25px;
            box-shadow: 0 4px 24px rgba(0, 0, 0, 0.3);
            border: 1px solid rgba(100, 149, 237, 0.15);
            transition: all 0.3s ease;
        }}
        .error-card:hover {{ 
            transform: translateY(-4px);
            box-shadow: 0 8px 32px rgba(100, 149, 237, 0.25);
            border-color: rgba(100, 149, 237, 0.3);
        }}
        .error-header {{ 
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 25px;
            padding-bottom: 20px;
            border-bottom: 2px solid rgba(100, 149, 237, 0.2);
        }}
        .error-number {{ 
            background: linear-gradient(135deg, #2196F3 0%, #1976D2 100%);
            color: white;
            padding: 10px 20px;
            border-radius: 25px;
            font-weight: 600;
            font-size: 16px;
            box-shadow: 0 4px 12px rgba(33, 150, 243, 0.3);
        }}
        .error-time {{ 
            color: #90CAF9;
            font-size: 14px;
            font-weight: 500;
        }}
        .section {{ margin: 25px 0; }}
        .section-title {{ 
            color: #64B5F6;
            font-size: 18px;
            font-weight: 600;
            margin-bottom: 12px;
            padding: 12px 16px;
            background: rgba(33, 150, 243, 0.1);
            border-left: 4px solid #2196F3;
            border-radius: 6px;
        }}
        .content {{ 
            color: #B3E5FC;
            line-height: 1.8;
            padding: 15px;
            font-size: 15px;
        }}
        .metadata {{ 
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
            gap: 15px;
            margin-top: 20px;
        }}
        .meta-item {{ 
            background: rgba(30, 50, 70, 0.5);
            padding: 15px;
            border-radius: 8px;
            border: 1px solid rgba(100, 149, 237, 0.15);
        }}
        .meta-label {{ 
            font-weight: 600;
            color: #64B5F6;
            font-size: 13px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }}
        .meta-value {{ 
            color: #B3E5FC;
            margin-top: 8px;
            word-break: break-all;
            font-size: 14px;
        }}
        .code-block {{ 
            background: #1a1a1a;
            color: #f8f8f2;
            padding: 20px;
            border-radius: 8px;
            overflow-x: auto;
            font-family: 'JetBrains Mono', 'Fira Code', 'Courier New', monospace;
            font-size: 13px;
            margin-top: 12px;
            border: 1px solid rgba(100, 149, 237, 0.2);
            line-height: 1.6;
        }}
        .link-button {{ 
            display: inline-block;
            background: linear-gradient(135deg, #2196F3 0%, #1976D2 100%);
            color: white;
            padding: 10px 20px;
            border-radius: 8px;
            text-decoration: none;
            margin-right: 12px;
            margin-top: 12px;
            font-weight: 500;
            transition: all 0.3s ease;
            box-shadow: 0 4px 12px rgba(33, 150, 243, 0.3);
        }}
        .link-button:hover {{ 
            background: linear-gradient(135deg, #1976D2 0%, #1565C0 100%);
            transform: translateY(-2px);
            box-shadow: 0 6px 16px rgba(33, 150, 243, 0.4);
        }}
        .processing {{ 
            background: linear-gradient(135deg, #FF6F00 0%, #FF8F00 100%);
            border: 2px solid #FFB74D;
            color: white;
            padding: 18px;
            border-radius: 12px;
            margin-bottom: 25px;
            text-align: center;
            font-weight: 600;
            box-shadow: 0 4px 16px rgba(255, 111, 0, 0.3);
            font-size: 15px;
        }}
        @keyframes pulse {{
            0%, 100% {{ opacity: 1; }}
            50% {{ opacity: 0.7; }}
        }}
        .processing {{
            animation: pulse 2s ease-in-out infinite;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🔬 OPEX RCA Report: {service_name}</h1>
            <div class="stats">
                <div class="stat">
                    <div class="stat-label">User</div>
                    <div class="stat-value">{user_id}</div>
                </div>
                <div class="stat">
                    <div class="stat-label">Total Errors</div>
                    <div class="stat-value" id="total-errors">{total_errors}</div>
                </div>
                <div class="stat">
                    <div class="stat-label">Processed</div>
                    <div class="stat-value" id="processed-count">0</div>
                </div>
                <div class="stat">
                    <div class="stat-label">Status</div>
                    <div class="stat-value" id="status">Processing...</div>
                </div>
            </div>
        </div>
        <div class="processing">⏳ Processing RCAs in real-time... Page auto-refreshes every 10 seconds</div>
        <div id="rca-container">
"""
        filepath.write_text(html_header)

    def _format_text_to_html(self, text: str) -> str:
        """Convert plain text with markdown-like formatting to HTML"""
        import html

        # Escape HTML special characters
        text = html.escape(text)

        # STEP 1: Extract and preserve code blocks FIRST (before any other processing)
        code_blocks = []

        def preserve_code_block(match):
            code_blocks.append(match.group(0))
            return f'___CODE_BLOCK_{len(code_blocks) - 1}___'

        # Match triple backtick code blocks (with optional language)
        # Pattern handles: ```lang\ncode\n``` OR ```\ncode\n``` OR ```code```
        text = re.sub(r'```(\w+)?[^\S\r\n]*\n?(.+?)\n?[^\S\r\n]*```', preserve_code_block, text, flags=re.DOTALL)

        # STEP 2: Convert ### headers to <h4>
        text = re.sub(r'###\s+(.+?)(?=\n|$)',
                      r'<h4 style="color: #64B5F6; margin-top: 20px; margin-bottom: 12px; font-size: 16px; font-weight: 600;">\1</h4>',
                      text)

        # STEP 3: Convert **bold** to <strong>
        text = re.sub(r'\*\*(.+?)\*\*', r'<strong style="color: #90CAF9;">\1</strong>', text)

        # STEP 4: Convert numbered lists (1. 2. 3. etc.)
        lines = text.split('\n')
        formatted_lines = []
        in_list = False

        for line in lines:
            # Check if line is a numbered list item
            if re.match(r'^\s*\d+\.\s+', line):
                if not in_list:
                    formatted_lines.append('<ol style="margin-left: 20px; margin-top: 12px; line-height: 1.8;">')
                    in_list = True
                # Extract content after number
                content = re.sub(r'^\s*\d+\.\s+', '', line)
                formatted_lines.append(f'<li style="margin-bottom: 10px; color: #B3E5FC;">{content}</li>')
            # Check if line is a bullet list item
            elif re.match(r'^\s*[-*]\s+', line):
                if not in_list:
                    formatted_lines.append('<ul style="margin-left: 20px; margin-top: 12px; line-height: 1.8;">')
                    in_list = True
                # Extract content after bullet
                content = re.sub(r'^\s*[-*]\s+', '', line)
                formatted_lines.append(f'<li style="margin-bottom: 10px; color: #B3E5FC;">{content}</li>')
            else:
                if in_list:
                    # Check if previous was ordered or unordered
                    if '<ol' in formatted_lines[-2] if len(formatted_lines) > 1 else '':
                        formatted_lines.append('</ol>')
                    else:
                        formatted_lines.append('</ul>')
                    in_list = False
                if line.strip():
                    formatted_lines.append(
                        f'<p style="margin-bottom: 12px; line-height: 1.7; color: #E3F2FD;">{line}</p>')
                else:
                    formatted_lines.append('<br>')

        # Close list if still open
        if in_list:
            if '<ol' in formatted_lines[-2] if len(formatted_lines) > 1 else '':
                formatted_lines.append('</ol>')
            else:
                formatted_lines.append('</ul>')

        result = '\n'.join(formatted_lines)

        # STEP 5: Convert inline code (`...`) - improved visibility on dark backgrounds
        # Only match inline code within a single line (no newlines)
        result = re.sub(
            r'`([^`\n]+)`',
            r'<code style="background: rgba(100, 181, 246, 0.25); color: #E3F2FD; padding: 3px 8px; border-radius: 4px; font-family: monospace; font-size: 13px; border: 1px solid rgba(100, 181, 246, 0.4); font-weight: 500;">\1</code>',
            result
        )

        # STEP 6: Restore code blocks (replace placeholders with formatted code)
        for i, block in enumerate(code_blocks):
            # Extract language and code content
            # Pattern handles various formats: ```lang\ncode``` or ```\ncode``` or ```code```
            lang_match = re.match(r'```(\w+)?', block)
            lang = lang_match.group(1) if lang_match and lang_match.group(1) else ''

            # Extract code content between backticks (flexible with newlines)
            code_match = re.search(r'```(?:\w+)?[^\S\r\n]*\n?(.+?)\n?[^\S\r\n]*```', block, re.DOTALL)
            if not code_match:
                continue
            code_content = code_match.group(1)

            # Normalize excessive blank lines in code blocks
            # LLM often generates double-spaced code - collapse to single spacing
            code_content = re.sub(r'\n\n+', '\n', code_content)

            # Strip leading/trailing whitespace
            code_content = code_content.strip()

            # Format the code block with dark styling
            formatted_code = f'<pre style="background: #1a1a1a; color: #f8f8f2; padding: 15px; border-radius: 6px; overflow-x: auto; margin: 12px 0; border: 1px solid rgba(100, 149, 237, 0.2);"><code class="language-{lang}">{code_content}</code></pre>'
            result = result.replace(f'___CODE_BLOCK_{i}___', formatted_code, 1)

        return result

    def _append_rca_to_html(self, filepath: Path, result: Dict[str, Any], error_num: int):
        """Append a single RCA result to the progressive HTML file"""
        rca = result.get("rca_analysis", {})
        root_cause = rca.get("root_cause", "Analysis in progress...")
        recommendations = rca.get("recommendations", "Analysis in progress...")

        # Format text to HTML with proper styling
        root_cause_html = self._format_text_to_html(root_cause)
        recommendations_html = self._format_text_to_html(recommendations)

        # Extract first 500 chars of stack trace for display
        stack_trace = result.get("stack_trace", "")[:500]

        error_html = f"""
        <!-- Error #{error_num} -->
        <div class="error-card">
            <div class="error-header">
                <span class="error-number">Error #{error_num}</span>
                <span class="error-time">{result.get('timestamp', 'N/A')}</span>
            </div>

            <div class="metadata">
                <div class="meta-item">
                    <div class="meta-label">Transaction ID</div>
                    <div class="meta-value">{result.get('intuit_tid', 'N/A')}</div>
                </div>
                <div class="meta-item">
                    <div class="meta-label">Host</div>
                    <div class="meta-value">{result.get('host', 'N/A')}</div>
                </div>
            </div>

            <div class="section">
                <div class="section-title">🔍 Root Cause Analysis</div>
                <div class="content">{root_cause_html}</div>
            </div>

            <div class="section">
                <div class="section-title">💡 Recommendations</div>
                <div class="content">{recommendations_html}</div>
            </div>

            <div class="section">
                <div class="section-title">📜 Stack Trace (Preview)</div>
                <pre class="code-block">{stack_trace}...</pre>
            </div>

            <div style="margin-top: 20px;">
                <a href="{result.get('splunk_link', '#')}" class="link-button" target="_blank">View in Splunk</a>
                <a href="{result.get('github_url', '#')}" class="link-button" target="_blank">View on GitHub</a>
            </div>
        </div>
"""

        # Append to file
        with open(filepath, 'a') as f:
            f.write(error_html)

        # Update processed count
        self._update_progress_count(filepath, error_num)

    def _update_progress_count(self, filepath: Path, count: int):
        """Update the processed count in the HTML file"""
        content = filepath.read_text()
        content = content.replace(
            '<div class="stat-value" id="processed-count">0</div>',
            f'<div class="stat-value" id="processed-count">{count}</div>'
        )
        # Also update any previous count
        content = re.sub(
            r'<div class="stat-value" id="processed-count">\d+</div>',
            f'<div class="stat-value" id="processed-count">{count}</div>',
            content
        )
        filepath.write_text(content)

    def _finalize_progressive_html(self, filepath: Path, total_processed: int):
        """Finalize the progressive HTML file"""
        html_footer = """
        </div>
    </div>
    <script>
        document.getElementById('status').textContent = 'Complete ✓';
        document.querySelector('.processing').style.display = 'none';
    </script>
</body>
</html>
"""
        with open(filepath, 'a') as f:
            f.write(html_footer)

        logger.info(f"✅ Progressive HTML report completed: {filepath}")
        logger.info(f"🌐 Final report: file://{filepath}")

    def _generate_html_report(
            self,
            service_name: str,
            time_range: str,
            rca_results: List[Dict[str, Any]],
            user_id: str
    ) -> str:
        """Generate HTML-formatted RCA report with CSS styling

        Args:
            service_name: Service name
            time_range: Time range analyzed
            rca_results: List of RCA analysis results
            user_id: User ID

        Returns:
            HTML string with styled RCA report
        """
        from datetime import datetime

        successful = len([r for r in rca_results if r.get("rca_analysis", {}).get("root_cause")])
        failed = len(rca_results) - successful

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>OPEX RCA Report - {service_name}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{ 
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            padding: 20px;
            line-height: 1.6;
        }}
        .container {{ 
            max-width: 1200px;
            margin: 0 auto;
            background: white;
            border-radius: 12px;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
            overflow: hidden;
        }}
        .header {{
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 40px;
            text-align: center;
        }}
        .header h1 {{ 
            font-size: 2.5em;
            margin-bottom: 10px;
            font-weight: 700;
        }}
        .header .subtitle {{
            font-size: 1.1em;
            opacity: 0.9;
        }}
        .stats {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 20px;
            padding: 30px 40px;
            background: #f8f9fa;
            border-bottom: 1px solid #e1e4e8;
        }}
        .stat-card {{
            background: white;
            padding: 20px;
            border-radius: 8px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
            text-align: center;
        }}
        .stat-card .label {{
            font-size: 0.9em;
            color: #666;
            margin-bottom: 8px;
        }}
        .stat-card .value {{
            font-size: 2em;
            font-weight: 700;
            color: #667eea;
        }}
        .content {{
            padding: 40px;
        }}
        .error-card {{
            background: #ffffff;
            border: 1px solid #e1e4e8;
            border-radius: 8px;
            padding: 30px;
            margin-bottom: 30px;
            box-shadow: 0 2px 12px rgba(0,0,0,0.08);
            transition: transform 0.2s, box-shadow 0.2s;
        }}
        .error-card:hover {{
            transform: translateY(-2px);
            box-shadow: 0 4px 20px rgba(0,0,0,0.15);
        }}
        .error-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 20px;
            padding-bottom: 15px;
            border-bottom: 2px solid #667eea;
        }}
        .error-title {{
            font-size: 1.5em;
            color: #2c3e50;
            font-weight: 600;
        }}
        .error-badge {{
            background: #dc3545;
            color: white;
            padding: 5px 15px;
            border-radius: 20px;
            font-size: 0.85em;
            font-weight: 600;
        }}
        .meta-info {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
            gap: 15px;
            margin-bottom: 25px;
            padding: 20px;
            background: #f8f9fa;
            border-radius: 6px;
        }}
        .meta-item {{
            display: flex;
            align-items: center;
        }}
        .meta-label {{
            font-weight: 600;
            color: #495057;
            margin-right: 8px;
        }}
        .meta-value {{
            color: #6c757d;
            word-break: break-all;
        }}
        .section {{
            margin: 25px 0;
        }}
        .section-title {{
            font-size: 1.2em;
            color: #495057;
            margin-bottom: 15px;
            padding-left: 15px;
            border-left: 4px solid #667eea;
            font-weight: 600;
        }}
        .rca-content {{
            background: #fff3cd;
            border-left: 4px solid #ffc107;
            padding: 20px;
            border-radius: 6px;
            margin: 15px 0;
        }}
        .recommendation {{
            background: #d1ecf1;
            border-left: 4px solid #17a2b8;
            padding: 20px;
            border-radius: 6px;
            margin: 15px 0;
        }}
        .code-block {{
            background: #2d2d2d;
            color: #f8f8f2;
            padding: 20px;
            border-radius: 6px;
            overflow-x: auto;
            font-family: 'Courier New', monospace;
            font-size: 0.9em;
            line-height: 1.5;
            max-height: 300px;
            overflow-y: auto;
        }}
        .link {{
            color: #667eea;
            text-decoration: none;
            font-weight: 500;
        }}
        .link:hover {{
            text-decoration: underline;
        }}
        .footer {{
            text-align: center;
            padding: 30px;
            background: #f8f9fa;
            color: #6c757d;
            font-size: 0.9em;
        }}
        .progress {{
            text-align: center;
            padding: 20px;
            color: #667eea;
            font-size: 1.1em;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🔬 OPEX RCA Report</h1>
            <div class="subtitle">{service_name}</div>
        </div>

        <div class="stats">
            <div class="stat-card">
                <div class="label">Generated For</div>
                <div class="value" style="font-size: 1.2em; color: #495057;">{user_id}</div>
            </div>
            <div class="stat-card">
                <div class="label">Time Range</div>
                <div class="value" style="font-size: 1.2em; color: #495057;">Last {time_range}</div>
            </div>
            <div class="stat-card">
                <div class="label">Total Errors</div>
                <div class="value">{len(rca_results)}</div>
            </div>
            <div class="stat-card">
                <div class="label">Success Rate</div>
                <div class="value" style="color: {'#28a745' if successful > 0 else '#dc3545'};">
                    {int((successful / len(rca_results) * 100) if rca_results else 0)}%
                </div>
            </div>
        </div>

        <div class="content">
"""

        # Add each error analysis
        for idx, result in enumerate(rca_results, 1):
            rca = result.get("rca_analysis", {})
            root_cause = rca.get("root_cause", "Analysis unavailable")
            recommendations = rca.get("recommendations", "No recommendations available")

            html += f"""
            <div class="error-card">
                <div class="error-header">
                    <div class="error-title">Error #{idx}</div>
                    <div class="error-badge">ERROR</div>
                </div>

                <div class="meta-info">
                    <div class="meta-item">
                        <span class="meta-label">🆔 Transaction ID:</span>
                        <span class="meta-value">{result.get('intuit_tid', 'N/A')}</span>
                    </div>
                    <div class="meta-item">
                        <span class="meta-label">🕐 Timestamp:</span>
                        <span class="meta-value">{result.get('timestamp', 'N/A')}</span>
                    </div>
                    <div class="meta-item">
                        <span class="meta-label">🖥️ Host:</span>
                        <span class="meta-value">{result.get('host', 'N/A')}</span>
                    </div>
                    <div class="meta-item">
                        <span class="meta-label">🔗 Links:</span>
                        <span class="meta-value">
                            <a href="{result.get('splunk_link', '#')}" class="link" target="_blank">Splunk</a> | 
                            <a href="{result.get('github_url', '#')}" class="link" target="_blank">GitHub</a>
                        </span>
                    </div>
                </div>

                <div class="section">
                    <div class="section-title">🔍 Root Cause Analysis</div>
                    <div class="rca-content">{root_cause}</div>
                </div>

                <div class="section">
                    <div class="section-title">💡 Recommendations</div>
                    <div class="recommendation">{recommendations}</div>
                </div>

                <div class="section">
                    <div class="section-title">📊 Stack Trace (First 500 chars)</div>
                    <div class="code-block">{result.get('stack_trace', 'No stack trace available')[:500]}</div>
                </div>
            </div>
"""

        html += f"""
        </div>

        <div class="footer">
            Generated at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Powered by OPEX RCA Tool
        </div>
    </div>
</body>
</html>
"""
        return html

    def _generate_report(
            self,
            service_name: str,
            time_range: str,
            rca_results: List[Dict[str, Any]],
            user_id: str
    ) -> Dict[str, Any]:
        """Generate comprehensive RCA report in HTML format and save to file

        Args:
            service_name: Service name
            time_range: Time range analyzed
            rca_results: List of RCA analysis results
            user_id: User ID

        Returns:
            Formatted report with HTML content and file path
        """
        import os
        from pathlib import Path

        # Generate HTML report
        html_report = self._generate_html_report(
            service_name=service_name,
            time_range=time_range,
            rca_results=rca_results,
            user_id=user_id
        )

        # Save HTML to file - use absolute path to project root
        project_root = Path(__file__).resolve().parent.parent.parent.parent.parent.parent
        reports_dir = project_root / "rca_reports"
        reports_dir.mkdir(exist_ok=True)

        # Create filename with timestamp
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_service_name = service_name.replace("/", "_").replace(" ", "_")
        filename = f"rca_report_{safe_service_name}_{timestamp}.html"
        filepath = reports_dir / filename

        # Write HTML to file
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(html_report)

        abs_filepath = filepath.absolute()
        logger.info(f"📄 HTML report saved to: {abs_filepath}")
        logger.info(f"🌐 Open in browser: file://{abs_filepath}")

        return {
            "status": "success",
            "service_name": service_name,
            "time_range": time_range,
            "errors_analyzed": len(rca_results),
            "report": html_report,
            "report_file": str(abs_filepath),
            "browser_url": f"file://{abs_filepath}",
            "rca_results": rca_results
        }

    def _run(
            self,
            config: RunnableConfig,
            service_name: str = "",
            time_range: str = "7d",
            error_threshold: int = 10,
            github_org: str = "billingcomm-prodconfig",
            tool_input: str = "",
            **kwargs
    ) -> Any:
        """Synchronous wrapper - not supported for this async tool

        This tool requires async execution. Use _arun instead.
        """
        raise NotImplementedError(
            "OpexRcaReportTool requires async execution. "
            "This tool cannot be run synchronously. "
            "Please use the async version (_arun) instead."
        )

