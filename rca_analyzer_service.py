"""
RCA Analyzer Service - Analyzes stack traces and generates root cause analysis with recommendations
"""

import logging
import re
import requests
import base64
from typing import Dict, Any, List, Optional
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage

from app.service.config import get_settings_for_env

logger = logging.getLogger(__name__)


class RCAAnalyzer:
    """Analyzes stack traces and generates AI-powered RCA with GitHub code context"""
    
    def __init__(self):
        """Initialize RCA Analyzer with LLM"""
        settings = get_settings_for_env()
        
        # Initialize LLM for RCA analysis
        self.llm = ChatOpenAI(
            base_url=settings.llm_base_url,
            model="gpt-4o-mini-2024-07-18",
            temperature=0.0,
            api_key="dummy-key-intuit-iam-auth-used",  # Placeholder, actual auth via Intuit IAM headers
        )
        
        logger.info("🤖 RCA Analyzer initialized with LLM")
        
    async def analyze_stack_trace(
            self,
            stack_trace: str,
            github_repo_url: str,
            additional_context: Optional[str] = None,
            intuit_headers: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """
        Analyze stack trace and identify root cause

        Args:
            stack_trace: Error stack trace
            github_repo_url: GitHub repository URL
            additional_context: Additional user-provided context
            intuit_headers: Intuit IAM authentication headers for LLM

        Returns:
            RCA analysis results
        """
        logger.info(f"🔍 Analyzing stack trace for: {github_repo_url}")
        
        # Store headers for LLM calls
        self.intuit_headers = intuit_headers or {}

        try:
            # Parse stack trace
            parsed_trace = self._parse_stack_trace(stack_trace)
            
            # Extract repository info
            repo_info = self._extract_repo_info(github_repo_url)
            
            # Fetch code from GitHub
            code_context = await self._fetch_code_from_github(parsed_trace, repo_info)
            
            # Identify root cause using LLM
            root_cause = await self._identify_root_cause(
                parsed_trace,
                code_context
            )
            
            # Generate recommendations using LLM
            recommendations = await self._generate_recommendations(
                parsed_trace,
                code_context,
                root_cause
            )
            
            return {
                "status": "success",
                "error_type": parsed_trace.get("error_type"),
                "error_message": parsed_trace.get("error_message"),
                "root_cause": root_cause,
                "recommendations": recommendations,
                "files_analyzed": [f["file"] for f in code_context.get("files_fetched", [])],
                "github_repo": github_repo_url
            }
            
        except Exception as e:
            logger.error(f"❌ RCA analysis failed: {str(e)}", exc_info=True)
            return {
                "status": "error",
                "error": str(e),
                "github_repo": github_repo_url
            }

    def _parse_stack_trace(self, stack_trace: str) -> Dict[str, Any]:
        """Parse stack trace to extract error details"""
        
        # Detect language
        language = "unknown"
        if "at " in stack_trace and ".java:" in stack_trace:
            language = "java"
        elif "File " in stack_trace and "line " in stack_trace:
            language = "python"
        elif "at Object." in stack_trace or ".js:" in stack_trace:
            language = "javascript"
        
        # Extract error type and message
        error_type = "Unknown"
        error_message = ""
        
        # Java error pattern
        java_error_pattern = r'([\w\.]+Exception|[\w\.]+Error):\s*(.+?)(?:\n|$)'
        # Python error pattern
        python_error_pattern = r'(\w+Error|Exception):\s*(.+?)(?:\n|$)'
        
        if language == "java":
            match = re.search(java_error_pattern, stack_trace)
            if match:
                error_type = match.group(1).split('.')[-1]  # Get just the exception name
                error_message = match.group(2).strip()
        elif language == "python":
            match = re.search(python_error_pattern, stack_trace)
            if match:
                error_type = match.group(1)
                error_message = match.group(2).strip()
        
        # Parse stack frames
        frames = []
        
        if language == "java":
            # Java stack frame pattern: at com.package.Class.method(File.java:123)
            java_frame_pattern = r'at\s+([\w\.$]+)\.([\w<>]+)\(([^:]+):(\d+)\)'
            for match in re.finditer(java_frame_pattern, stack_trace):
                class_path = match.group(1)
                method = match.group(2)
                file = match.group(3)
                line = int(match.group(4))
                
                frames.append({
                    "file": file,
                    "class": class_path,
                    "method": method,
                    "line": line,
                    "language": "java"
                })
        elif language == "python":
            # Python stack frame pattern: File "/path/file.py", line 123, in function
            python_frame_pattern = r'File\s+"([^"]+)",\s+line\s+(\d+),\s+in\s+(\w+)'
            for match in re.finditer(python_frame_pattern, stack_trace):
                file_path = match.group(1)
                line = int(match.group(2))
                function = match.group(3)
                
                frames.append({
                    "file": file_path.split('/')[-1],
                    "path": file_path,
                    "function": function,
                    "line": line,
                    "language": "python"
                })
        
        return {
            "language": language,
            "error_type": error_type,
            "error_message": error_message,
            "frames": frames,
            "raw_trace": stack_trace
        }

    def _extract_repo_info(self, github_repo_url: str) -> Dict[str, str]:
        """Extract organization and repository name from GitHub URL"""
        # Pattern: https://github.intuit.com/org/repo
        pattern = r'https://github\.intuit\.com/([^/]+)/([^/]+)'
        match = re.search(pattern, github_repo_url)
        
        if match:
            return {
                "org": match.group(1),
                "repo": match.group(2),
                "base_url": "https://github.intuit.com"
            }
        else:
            # Try generic GitHub pattern
            pattern = r'https://github\.com/([^/]+)/([^/]+)'
            match = re.search(pattern, github_repo_url)
            if match:
                return {
                    "org": match.group(1),
                    "repo": match.group(2),
                    "base_url": "https://github.com"
                }
        
        return {
            "org": "unknown",
            "repo": "unknown",
            "base_url": "https://github.intuit.com"
        }

    async def _fetch_code_from_github(
            self,
            parsed_trace: Dict[str, Any],
            repo_info: Dict[str, str]
    ) -> Dict[str, Any]:
        """Fetch relevant code files from GitHub using code search"""
        settings = get_settings_for_env()
        github_token = settings.github_token
        
        if not github_token:
            logger.warning("⚠️ No GitHub token provided, skipping code fetch")
            return {"files_fetched": [], "code_snippets": {}}
        
        org = repo_info["org"]
        repo = repo_info["repo"]
        base_url = repo_info["base_url"]
        
        # Construct GitHub API base URL
        if "github.intuit.com" in base_url:
            api_base_url = "https://github.intuit.com/api/v3"
        else:
            api_base_url = "https://api.github.com"
        
        headers = {
            "Authorization": f"token {github_token}",
            "Accept": "application/vnd.github.v3+json"
        }
        
        files_fetched = []
        code_snippets = {}
        
        # Fetch code for each frame in the stack trace
        for frame in parsed_trace.get("frames", [])[:5]:  # Limit to first 5 frames
            file_name = frame.get("file", "")
            
            if not file_name or file_name == "Unknown":
                continue
            
            logger.info(f"🔍 Searching for: {file_name} in {org}/{repo}")
            
            try:
                # Use GitHub code search to find the file
                search_query = f"{file_name} repo:{org}/{repo}"
                search_url = f"{api_base_url}/search/code"
                search_params = {"q": search_query}
                
                search_response = requests.get(
                    search_url,
                    headers=headers,
                    params=search_params,
                    timeout=10
                )
                
                if search_response.status_code == 200:
                    search_results = search_response.json()
                    
                    if search_results.get("total_count", 0) > 0:
                        # Get the first result
                        first_result = search_results["items"][0]
                        file_path = first_result["path"]
                        
                        logger.info(f"✅ Found file: {file_path}")
                        
                        # Fetch the actual file content
                        content_url = f"{api_base_url}/repos/{org}/{repo}/contents/{file_path}"
                        content_response = requests.get(
                            content_url,
                            headers=headers,
                            timeout=10
                        )
                        
                        if content_response.status_code == 200:
                            content_data = content_response.json()
                            
                            # Decode base64 content
                            if "content" in content_data:
                                file_content = base64.b64decode(content_data["content"]).decode('utf-8')
                                
                                files_fetched.append({
                                    "file": file_name,
                                    "path": file_path,
                                    "line": frame.get("line"),
                                    "method": frame.get("method") or frame.get("function")
                                })
                                
                                code_snippets[file_path] = file_content
                                logger.info(f"✅ Fetched content for: {file_path} ({len(file_content)} bytes)")
                            else:
                                logger.warning(f"⚠️ No content in response for: {file_path}")
                        else:
                            logger.warning(f"⚠️ Failed to fetch content for: {file_path} (status: {content_response.status_code})")
                    else:
                        logger.warning(f"⚠️ Code search returned no results for {file_name}")
                else:
                    logger.warning(f"⚠️ Code search failed with status: {search_response.status_code}")
                    
            except Exception as e:
                logger.error(f"❌ Error fetching {file_name}: {str(e)}")
                continue
        
        return {
            "files_fetched": files_fetched,
            "code_snippets": code_snippets
        }

    async def _identify_root_cause(
            self,
            parsed_trace: Dict[str, Any],
            code_context: Dict[str, Any]
    ) -> str:
        """Use LLM to identify root cause based on stack trace and code context"""
        
        # Construct prompt for LLM
        system_prompt = """You are an expert software engineer specializing in root cause analysis of production errors.
Analyze the provided stack trace and code context to identify the root cause of the error.

Focus on:
1. What specifically caused the error
2. Why the error occurred (dependency issues, null references, configuration problems, etc.)
3. The sequence of events leading to the error

Provide a clear, concise root cause analysis."""

        # Build code context string
        code_context_str = ""
        for file_path, code in code_context.get("code_snippets", {}).items():
            code_context_str += f"\n### File: {file_path}\n```\n{code[:1000]}...\n```\n"
        
        user_prompt = f"""Error Type: {parsed_trace.get('error_type')}
Error Message: {parsed_trace.get('error_message')}

Stack Trace:
{parsed_trace.get('raw_trace')}

Code Context:
{code_context_str if code_context_str else 'No code context available'}

Analyze the above error and provide a detailed root cause analysis."""

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ]
        
        # Call LLM with authentication headers
        response = await self.llm.ainvoke(messages, extra_headers=self.intuit_headers)
        
        return response.content

    async def _generate_recommendations(
            self,
            parsed_trace: Dict[str, Any],
            code_context: Dict[str, Any],
            root_cause: str
    ) -> str:
        """Use LLM to generate actionable recommendations"""
        
        system_prompt = """You are an expert software engineer providing actionable recommendations to fix production errors.

Based on the root cause analysis and code context, provide:
1. Immediate fixes to resolve the error
2. Long-term solutions to prevent similar issues
3. Best practices and prevention strategies

Format your recommendations as clear, actionable steps."""

        # Build code context string
        code_context_str = ""
        for file_path, code in code_context.get("code_snippets", {}).items():
            code_context_str += f"\n### File: {file_path}\n```\n{code[:1000]}...\n```\n"
        
        user_prompt = f"""Root Cause:
{root_cause}

Stack Trace:
{parsed_trace.get('raw_trace')}

Code Context:
{code_context_str if code_context_str else 'No code context available'}

Based on the root cause analysis above, here are specific, actionable recommendations to address the issue:

Provide detailed, actionable recommendations."""

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ]
        
        # Call LLM with authentication headers
        response = await self.llm.ainvoke(messages, extra_headers=self.intuit_headers)
        
        return response.content

