"""ECS Task Failure Investigator - Detects and analyzes stopped ECS tasks."""

import boto3
from datetime import datetime, timedelta, timezone
from typing import Optional
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text

from .config import config

console = Console()


# Common ECS failure reasons and their remediation steps
FAILURE_REMEDIATION = {
    "OutOfMemoryError": {
        "cause": "Container exceeded its memory limit",
        "remediation": [
            "Increase the memory allocation in the task definition",
            "Profile the application to identify memory leaks",
            "Check if the container has a memory leak (growing RSS over time)",
            "Consider using memory-optimized instance types",
        ],
    },
    "CannotPullContainerError": {
        "cause": "ECS agent failed to pull the container image",
        "remediation": [
            "Verify the image URI and tag exist in the registry",
            "Check ECR repository permissions (ecr:GetDownloadUrlForLayer, ecr:BatchGetImage)",
            "Ensure the task execution role has ECR access",
            "Check VPC endpoints or NAT gateway for ECR connectivity",
            "Verify the image was pushed successfully (check image manifest)",
        ],
    },
    "CannotStartContainerError": {
        "cause": "Container failed to start",
        "remediation": [
            "Check the container entrypoint and command configuration",
            "Verify environment variables are correctly set",
            "Check if required secrets/parameters are accessible",
            "Review container health check configuration",
            "Test the container locally with the same configuration",
        ],
    },
    "ResourceNotFoundException": {
        "cause": "A required AWS resource was not found",
        "remediation": [
            "Verify the task definition ARN exists",
            "Check if referenced secrets in Secrets Manager exist",
            "Ensure SSM parameters referenced in the task definition exist",
            "Verify log group exists if using awslogs driver",
        ],
    },
    "EssentialContainerExited": {
        "cause": "An essential container in the task exited",
        "remediation": [
            "Check container logs for the exit reason",
            "Verify the application exits cleanly (exit code 0 = normal)",
            "Non-zero exit codes indicate application errors",
            "Check if the process received SIGKILL (exit code 137 = OOM)",
            "Exit code 1 usually means unhandled application error",
        ],
    },
    "TaskFailedElbHealthChecks": {
        "cause": "Task failed ELB health checks and was deregistered",
        "remediation": [
            "Check the health check path returns HTTP 200",
            "Verify the container is listening on the correct port",
            "Increase health check grace period if app needs warmup time",
            "Check security groups allow traffic from ALB to container",
            "Review application startup time vs health check interval",
        ],
    },
    "ServiceSchedulerInitiated": {
        "cause": "The ECS service scheduler stopped the task",
        "remediation": [
            "This is usually normal during deployments (rolling update)",
            "Check if a new deployment was triggered",
            "Verify desired count matches running count",
            "Check for scaling events that reduced desired count",
        ],
    },
    "SpotInterruption": {
        "cause": "EC2 Spot instance was interrupted",
        "remediation": [
            "This is expected behavior with Spot instances",
            "Ensure tasks are distributed across multiple capacity providers",
            "Consider using a mix of On-Demand and Spot capacity",
            "Implement graceful shutdown handling (SIGTERM)",
        ],
    },
}


class ECSInvestigator:
    """Investigates ECS task failures and provides analysis."""

    def __init__(self):
        session = boto3.Session(**config.get_boto_session_kwargs())
        self.ecs_client = session.client("ecs")
        self.ec2_client = session.client("ec2")

    def list_clusters(self) -> list[str]:
        """List all ECS clusters in the account."""
        clusters = []
        paginator = self.ecs_client.get_paginator("list_clusters")
        for page in paginator.paginate():
            clusters.extend(page["clusterArns"])
        return clusters

    def list_services(self, cluster: str) -> list[str]:
        """List all services in a cluster."""
        services = []
        paginator = self.ecs_client.get_paginator("list_services")
        for page in paginator.paginate(cluster=cluster):
            services.extend(page["serviceArns"])
        return services

    def get_stopped_tasks(
        self, cluster: str, service: Optional[str] = None, hours: int = 24
    ) -> list[dict]:
        """Get recently stopped tasks from a cluster."""
        kwargs = {
            "cluster": cluster,
            "desiredStatus": "STOPPED",
        }
        if service:
            kwargs["serviceName"] = service

        task_arns = []
        paginator = self.ecs_client.get_paginator("list_tasks")
        for page in paginator.paginate(**kwargs):
            task_arns.extend(page.get("taskArns", []))

        if not task_arns:
            return []

        # Describe tasks in batches of 100 (API limit)
        all_tasks = []
        for i in range(0, len(task_arns), 100):
            batch = task_arns[i : i + 100]
            response = self.ecs_client.describe_tasks(cluster=cluster, tasks=batch)
            all_tasks.extend(response.get("tasks", []))

        # Filter by time window
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        recent_tasks = [
            task
            for task in all_tasks
            if task.get("stoppedAt", datetime.now(timezone.utc)) >= cutoff
        ]

        return sorted(
            recent_tasks, key=lambda t: t.get("stoppedAt", datetime.min.replace(tzinfo=timezone.utc)), reverse=True
        )

    def analyze_task_failure(self, task: dict) -> dict:
        """Analyze a single task failure and provide diagnosis."""
        stop_reason = task.get("stoppedReason", "Unknown")
        stop_code = task.get("stopCode", "Unknown")
        exit_codes = []
        container_reasons = []

        for container in task.get("containers", []):
            if container.get("exitCode") is not None and container["exitCode"] != 0:
                exit_codes.append(
                    {
                        "container": container["name"],
                        "exit_code": container["exitCode"],
                        "reason": container.get("reason", "No reason provided"),
                    }
                )
            if container.get("reason"):
                container_reasons.append(
                    {"container": container["name"], "reason": container["reason"]}
                )

        # Match against known failure patterns
        matched_pattern = None
        for pattern, info in FAILURE_REMEDIATION.items():
            if pattern.lower() in stop_reason.lower() or pattern.lower() in str(
                container_reasons
            ).lower():
                matched_pattern = {"pattern": pattern, **info}
                break

        # Analyze exit codes
        exit_code_analysis = []
        for ec in exit_codes:
            code = ec["exit_code"]
            if code == 137:
                ec["analysis"] = "SIGKILL - Usually OOM killed by the kernel or Docker"
            elif code == 143:
                ec["analysis"] = "SIGTERM - Graceful shutdown requested"
            elif code == 1:
                ec["analysis"] = "General application error"
            elif code == 126:
                ec["analysis"] = "Command not executable (permission issue)"
            elif code == 127:
                ec["analysis"] = "Command not found (binary missing in container)"
            elif code == 139:
                ec["analysis"] = "SIGSEGV - Segmentation fault"
            else:
                ec["analysis"] = f"Application-specific exit code ({code})"
            exit_code_analysis.append(ec)

        return {
            "task_arn": task.get("taskArn", "Unknown"),
            "task_definition": task.get("taskDefinitionArn", "Unknown"),
            "stop_reason": stop_reason,
            "stop_code": stop_code,
            "stopped_at": task.get("stoppedAt"),
            "started_at": task.get("startedAt"),
            "exit_codes": exit_code_analysis,
            "container_reasons": container_reasons,
            "matched_pattern": matched_pattern,
            "launch_type": task.get("launchType", "Unknown"),
            "platform_version": task.get("platformVersion", "Unknown"),
            "connectivity": task.get("connectivity", "Unknown"),
        }

    def investigate_cluster(
        self, cluster: str, service: Optional[str] = None, hours: int = 24
    ) -> list[dict]:
        """Full investigation of task failures in a cluster."""
        console.print(
            f"\n[bold blue]Investigating ECS Task Failures[/bold blue]"
        )
        console.print(f"  Cluster: [cyan]{cluster}[/cyan]")
        if service:
            console.print(f"  Service: [cyan]{service}[/cyan]")
        console.print(f"  Time window: Last [cyan]{hours}[/cyan] hours\n")

        with console.status("[bold green]Fetching stopped tasks..."):
            stopped_tasks = self.get_stopped_tasks(cluster, service, hours)

        if not stopped_tasks:
            console.print(
                Panel(
                    "[green]No stopped tasks found in the specified time window.[/green]",
                    title="All Clear",
                    border_style="green",
                )
            )
            return []

        console.print(
            f"[yellow]Found {len(stopped_tasks)} stopped task(s)[/yellow]\n"
        )

        # Limit investigation
        tasks_to_investigate = stopped_tasks[: config.max_tasks_to_investigate]
        analyses = []

        for task in tasks_to_investigate:
            analysis = self.analyze_task_failure(task)
            analyses.append(analysis)
            self._print_task_analysis(analysis)

        # Print summary
        self._print_summary(analyses)
        return analyses

    def _print_task_analysis(self, analysis: dict):
        """Pretty print a task failure analysis."""
        task_id = analysis["task_arn"].split("/")[-1]

        # Header
        title = f"Task: {task_id}"
        content = []

        content.append(f"[bold]Stop Reason:[/bold] {analysis['stop_reason']}")
        content.append(f"[bold]Stop Code:[/bold] {analysis['stop_code']}")
        content.append(f"[bold]Launch Type:[/bold] {analysis['launch_type']}")

        if analysis["stopped_at"]:
            content.append(
                f"[bold]Stopped At:[/bold] {analysis['stopped_at'].strftime('%Y-%m-%d %H:%M:%S UTC')}"
            )

        # Exit codes
        if analysis["exit_codes"]:
            content.append("\n[bold]Container Exit Codes:[/bold]")
            for ec in analysis["exit_codes"]:
                content.append(
                    f"  - {ec['container']}: exit code {ec['exit_code']} ({ec['analysis']})"
                )

        # Matched pattern with remediation
        if analysis["matched_pattern"]:
            pattern = analysis["matched_pattern"]
            content.append(f"\n[bold red]Identified Issue: {pattern['pattern']}[/bold red]")
            content.append(f"[bold]Root Cause:[/bold] {pattern['cause']}")
            content.append("\n[bold green]Recommended Actions:[/bold green]")
            for i, step in enumerate(pattern["remediation"], 1):
                content.append(f"  {i}. {step}")

        console.print(
            Panel(
                "\n".join(content),
                title=title,
                border_style="red" if analysis["matched_pattern"] else "yellow",
            )
        )

    def _print_summary(self, analyses: list[dict]):
        """Print a summary table of all investigated tasks."""
        table = Table(title="Task Failure Summary", show_lines=True)
        table.add_column("Task ID", style="cyan", width=12)
        table.add_column("Stop Reason", style="red", width=30)
        table.add_column("Exit Codes", style="yellow", width=15)
        table.add_column("Pattern", style="green", width=20)
        table.add_column("Stopped At", style="dim", width=20)

        for analysis in analyses:
            task_id = analysis["task_arn"].split("/")[-1][:12]
            exit_codes = ", ".join(
                [f"{ec['container']}:{ec['exit_code']}" for ec in analysis["exit_codes"]]
            ) or "N/A"
            pattern = (
                analysis["matched_pattern"]["pattern"]
                if analysis["matched_pattern"]
                else "Unknown"
            )
            stopped = (
                analysis["stopped_at"].strftime("%m-%d %H:%M")
                if analysis["stopped_at"]
                else "N/A"
            )

            table.add_row(task_id, analysis["stop_reason"][:30], exit_codes, pattern, stopped)

        console.print("\n")
        console.print(table)

    def get_service_events(self, cluster: str, service: str, limit: int = 10) -> list[dict]:
        """Get recent service events for troubleshooting."""
        response = self.ecs_client.describe_services(
            cluster=cluster, services=[service]
        )

        if not response.get("services"):
            console.print(f"[red]Service '{service}' not found in cluster '{cluster}'[/red]")
            return []

        svc = response["services"][0]
        events = svc.get("events", [])[:limit]

        console.print(f"\n[bold blue]Recent Events for Service: {service}[/bold blue]\n")

        for event in events:
            timestamp = event["createdAt"].strftime("%Y-%m-%d %H:%M:%S")
            message = event["message"]

            # Color code based on message content
            if "steady state" in message.lower():
                style = "green"
            elif "unable" in message.lower() or "failed" in message.lower():
                style = "red"
            elif "registered" in message.lower() or "started" in message.lower():
                style = "cyan"
            else:
                style = "yellow"

            console.print(f"  [{style}]{timestamp}[/{style}] {message}")

        return events

    def check_service_health(self, cluster: str, service: str) -> dict:
        """Check the health status of an ECS service."""
        response = self.ecs_client.describe_services(
            cluster=cluster, services=[service]
        )

        if not response.get("services"):
            console.print(f"[red]Service '{service}' not found[/red]")
            return {}

        svc = response["services"][0]

        health = {
            "service_name": svc["serviceName"],
            "status": svc["status"],
            "desired_count": svc["desiredCount"],
            "running_count": svc["runningCount"],
            "pending_count": svc["pendingCount"],
            "launch_type": svc.get("launchType", "N/A"),
            "deployments": len(svc.get("deployments", [])),
            "task_definition": svc["taskDefinition"],
            "health_check_grace_period": svc.get("healthCheckGracePeriodSeconds", "N/A"),
        }

        # Determine overall health
        if health["running_count"] == health["desired_count"] and health["pending_count"] == 0:
            health["overall"] = "HEALTHY"
            color = "green"
        elif health["running_count"] == 0:
            health["overall"] = "DOWN"
            color = "red"
        elif health["running_count"] < health["desired_count"]:
            health["overall"] = "DEGRADED"
            color = "yellow"
        else:
            health["overall"] = "SCALING"
            color = "cyan"

        # Pretty print
        console.print(f"\n[bold blue]Service Health Check[/bold blue]")
        console.print(
            Panel(
                f"[bold]Service:[/bold] {health['service_name']}\n"
                f"[bold]Status:[/bold] [{color}]{health['overall']}[/{color}]\n"
                f"[bold]Running/Desired:[/bold] {health['running_count']}/{health['desired_count']}\n"
                f"[bold]Pending:[/bold] {health['pending_count']}\n"
                f"[bold]Active Deployments:[/bold] {health['deployments']}\n"
                f"[bold]Task Definition:[/bold] {health['task_definition'].split('/')[-1]}",
                title="Health Report",
                border_style=color,
            )
        )

        return health
