"""CloudWatch Log Analyzer - Pull and analyze ECS container logs."""

import re
import boto3
from datetime import datetime, timedelta, timezone
from typing import Optional
from collections import Counter
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.syntax import Syntax

from .config import config

console = Console()

# Patterns that indicate errors in logs
ERROR_PATTERNS = [
    (r"(?i)\b(error|exception|fatal|panic|critical)\b", "ERROR"),
    (r"(?i)\b(warn|warning)\b", "WARNING"),
    (r"(?i)(traceback|stack\s*trace)", "TRACEBACK"),
    (r"(?i)(oom|out\s*of\s*memory|memory\s*limit)", "MEMORY"),
    (r"(?i)(timeout|timed?\s*out|deadline\s*exceeded)", "TIMEOUT"),
    (r"(?i)(connection\s*refused|connection\s*reset|ECONNREFUSED)", "CONNECTION"),
    (r"(?i)(permission\s*denied|access\s*denied|unauthorized|403)", "PERMISSION"),
    (r"(?i)(not\s*found|404|no\s*such\s*file)", "NOT_FOUND"),
    (r"(?i)(disk\s*full|no\s*space\s*left)", "DISK"),
    (r"(?i)(killed|sigkill|sigterm|signal\s*\d+)", "SIGNAL"),
]


class LogAnalyzer:
    """Analyzes CloudWatch logs from ECS tasks."""

    def __init__(self):
        session = boto3.Session(**config.get_boto_session_kwargs())
        self.logs_client = session.client("logs")
        self.ecs_client = session.client("ecs")

    def get_log_group_for_service(self, cluster: str, service: str) -> Optional[str]:
        """Determine the CloudWatch log group for an ECS service."""
        # Describe the service to get the task definition
        response = self.ecs_client.describe_services(
            cluster=cluster, services=[service]
        )

        if not response.get("services"):
            return None

        task_def_arn = response["services"][0]["taskDefinition"]

        # Describe the task definition to get log configuration
        td_response = self.ecs_client.describe_task_definition(
            taskDefinition=task_def_arn
        )

        task_def = td_response["taskDefinition"]
        log_groups = []

        for container in task_def.get("containerDefinitions", []):
            log_config = container.get("logConfiguration", {})
            if log_config.get("logDriver") == "awslogs":
                options = log_config.get("options", {})
                group = options.get("awslogs-group")
                if group:
                    log_groups.append(group)

        return log_groups[0] if log_groups else None

    def get_log_streams(
        self, log_group: str, prefix: Optional[str] = None, limit: int = 10
    ) -> list[dict]:
        """Get recent log streams from a log group."""
        kwargs = {
            "logGroupName": log_group,
            "orderBy": "LastEventTime",
            "descending": True,
            "limit": limit,
        }
        if prefix:
            kwargs["logStreamNamePrefix"] = prefix

        try:
            response = self.logs_client.describe_log_streams(**kwargs)
            return response.get("logStreams", [])
        except self.logs_client.exceptions.ResourceNotFoundException:
            console.print(f"[red]Log group '{log_group}' not found[/red]")
            return []

    def fetch_logs(
        self,
        log_group: str,
        hours: int = 2,
        stream_prefix: Optional[str] = None,
        filter_pattern: Optional[str] = None,
    ) -> list[dict]:
        """Fetch logs from CloudWatch with optional filtering."""
        start_time = int(
            (datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp() * 1000
        )
        end_time = int(datetime.now(timezone.utc).timestamp() * 1000)

        kwargs = {
            "logGroupName": log_group,
            "startTime": start_time,
            "endTime": end_time,
            "interleaved": True,
        }

        if stream_prefix:
            kwargs["logStreamNamePrefix"] = stream_prefix
        if filter_pattern:
            kwargs["filterPattern"] = filter_pattern

        all_events = []
        try:
            paginator = self.logs_client.get_paginator("filter_log_events")
            for page in paginator.paginate(**kwargs):
                all_events.extend(page.get("events", []))
                # Limit to prevent memory issues
                if len(all_events) > 10000:
                    break
        except self.logs_client.exceptions.ResourceNotFoundException:
            console.print(f"[red]Log group '{log_group}' not found[/red]")
            return []

        return all_events

    def analyze_logs(
        self,
        cluster: str,
        service: str,
        hours: int = 2,
        log_group: Optional[str] = None,
    ) -> dict:
        """Analyze logs for errors and anomalies."""
        console.print(f"\n[bold blue]Analyzing Logs[/bold blue]")
        console.print(f"  Cluster: [cyan]{cluster}[/cyan]")
        console.print(f"  Service: [cyan]{service}[/cyan]")
        console.print(f"  Time window: Last [cyan]{hours}[/cyan] hours\n")

        # Determine log group
        if not log_group:
            with console.status("[bold green]Discovering log group..."):
                log_group = self.get_log_group_for_service(cluster, service)

        if not log_group:
            console.print(
                "[red]Could not determine log group. Specify with --log-group.[/red]"
            )
            return {}

        console.print(f"  Log Group: [cyan]{log_group}[/cyan]\n")

        # Fetch logs
        with console.status("[bold green]Fetching logs from CloudWatch..."):
            events = self.fetch_logs(log_group, hours=hours)

        if not events:
            console.print("[yellow]No log events found in the specified time window.[/yellow]")
            return {"log_group": log_group, "total_events": 0, "errors": []}

        console.print(f"  Total log events: [cyan]{len(events)}[/cyan]\n")

        # Analyze for errors
        errors = []
        error_categories = Counter()
        error_timeline = {}

        for event in events:
            message = event.get("message", "")
            timestamp = datetime.fromtimestamp(
                event["timestamp"] / 1000, tz=timezone.utc
            )

            for pattern, category in ERROR_PATTERNS:
                if re.search(pattern, message):
                    errors.append(
                        {
                            "timestamp": timestamp,
                            "category": category,
                            "message": message.strip()[:200],
                            "stream": event.get("logStreamName", "unknown"),
                        }
                    )
                    error_categories[category] += 1

                    # Timeline bucketing (per hour)
                    hour_key = timestamp.strftime("%Y-%m-%d %H:00")
                    if hour_key not in error_timeline:
                        error_timeline[hour_key] = Counter()
                    error_timeline[hour_key][category] += 1
                    break  # Only match first pattern per line

        # Print results
        self._print_error_summary(error_categories, len(events))
        self._print_error_timeline(error_timeline)
        self._print_recent_errors(errors[-20:])  # Last 20 errors

        return {
            "log_group": log_group,
            "total_events": len(events),
            "total_errors": len(errors),
            "error_categories": dict(error_categories),
            "errors": errors,
        }

    def tail_logs(
        self,
        cluster: str,
        service: str,
        lines: int = 50,
        log_group: Optional[str] = None,
    ):
        """Display the most recent log lines."""
        if not log_group:
            log_group = self.get_log_group_for_service(cluster, service)

        if not log_group:
            console.print("[red]Could not determine log group.[/red]")
            return

        console.print(f"\n[bold blue]Recent Logs: {service}[/bold blue]")
        console.print(f"  Log Group: [cyan]{log_group}[/cyan]\n")

        # Get the most recent stream
        streams = self.get_log_streams(log_group, limit=3)
        if not streams:
            console.print("[yellow]No log streams found.[/yellow]")
            return

        for stream in streams[:1]:
            stream_name = stream["logStreamName"]
            response = self.logs_client.get_log_events(
                logGroupName=log_group,
                logStreamName=stream_name,
                limit=lines,
                startFromHead=False,
            )

            events = response.get("events", [])
            console.print(f"  Stream: [dim]{stream_name}[/dim]\n")

            for event in events:
                timestamp = datetime.fromtimestamp(
                    event["timestamp"] / 1000, tz=timezone.utc
                ).strftime("%H:%M:%S")
                message = event["message"].strip()

                # Color code based on content
                if any(
                    re.search(p, message)
                    for p, _ in ERROR_PATTERNS[:3]
                ):
                    style = "red"
                elif re.search(r"(?i)\bwarn", message):
                    style = "yellow"
                else:
                    style = "white"

                console.print(f"  [dim]{timestamp}[/dim] [{style}]{message}[/{style}]")

    def _print_error_summary(self, error_categories: Counter, total_events: int):
        """Print error category summary."""
        if not error_categories:
            console.print(
                Panel(
                    "[green]No errors detected in the log stream.[/green]",
                    title="Log Analysis",
                    border_style="green",
                )
            )
            return

        table = Table(title="Error Categories", show_lines=True)
        table.add_column("Category", style="red", width=15)
        table.add_column("Count", style="yellow", justify="right", width=8)
        table.add_column("% of Total", style="cyan", justify="right", width=10)
        table.add_column("Severity", width=10)

        severity_map = {
            "ERROR": "[red]HIGH[/red]",
            "TRACEBACK": "[red]HIGH[/red]",
            "MEMORY": "[red]CRITICAL[/red]",
            "SIGNAL": "[red]CRITICAL[/red]",
            "TIMEOUT": "[yellow]MEDIUM[/yellow]",
            "CONNECTION": "[yellow]MEDIUM[/yellow]",
            "PERMISSION": "[yellow]MEDIUM[/yellow]",
            "DISK": "[red]CRITICAL[/red]",
            "NOT_FOUND": "[cyan]LOW[/cyan]",
            "WARNING": "[cyan]LOW[/cyan]",
        }

        for category, count in error_categories.most_common():
            pct = (count / total_events) * 100
            severity = severity_map.get(category, "[yellow]MEDIUM[/yellow]")
            table.add_row(category, str(count), f"{pct:.2f}%", severity)

        console.print(table)

    def _print_error_timeline(self, error_timeline: dict):
        """Print error distribution over time."""
        if not error_timeline:
            return

        console.print(f"\n[bold]Error Timeline:[/bold]")
        for hour, categories in sorted(error_timeline.items()):
            total = sum(categories.values())
            bar = "█" * min(total, 50)
            breakdown = ", ".join(
                [f"{cat}:{cnt}" for cat, cnt in categories.most_common(3)]
            )
            console.print(f"  [dim]{hour}[/dim] [red]{bar}[/red] {total} ({breakdown})")

    def _print_recent_errors(self, errors: list[dict]):
        """Print most recent error messages."""
        if not errors:
            return

        console.print(f"\n[bold]Recent Errors (last {len(errors)}):[/bold]\n")
        for error in errors[-10:]:
            timestamp = error["timestamp"].strftime("%H:%M:%S")
            category = error["category"]
            message = error["message"][:120]
            console.print(
                f"  [dim]{timestamp}[/dim] [red][{category}][/red] {message}"
            )
