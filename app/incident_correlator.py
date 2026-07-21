"""Incident Correlator - Correlate alerts, logs, metrics, and deployments during outages."""

import boto3
from datetime import datetime, timedelta, timezone
from typing import Optional
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.tree import Tree

from .config import config

console = Console()


class IncidentCorrelator:
    """Correlates various signals during an incident to identify root cause."""

    def __init__(self):
        session = boto3.Session(**config.get_boto_session_kwargs())
        self.ecs_client = session.client("ecs")
        self.cloudwatch_client = session.client("cloudwatch")
        self.logs_client = session.client("logs")
        self.events_client = session.client("events")

    def correlate_incident(
        self, cluster: str, service: str, hours: int = 2
    ) -> dict:
        """Run full incident correlation for a service."""
        console.print(f"\n[bold red]Incident Correlation Report[/bold red]")
        console.print(f"  Cluster: [cyan]{cluster}[/cyan]")
        console.print(f"  Service: [cyan]{service}[/cyan]")
        console.print(f"  Time window: Last [cyan]{hours}[/cyan] hours\n")

        report = {
            "cluster": cluster,
            "service": service,
            "time_window_hours": hours,
            "findings": [],
            "timeline": [],
            "root_cause_candidates": [],
        }

        # 1. Check service status
        console.print("[bold]1. Checking service status...[/bold]")
        service_status = self._check_service_status(cluster, service)
        report["service_status"] = service_status

        # 2. Check recent deployments
        console.print("[bold]2. Checking recent deployments...[/bold]")
        deployments = self._check_recent_deployments(cluster, service, hours)
        report["recent_deployments"] = deployments

        # 3. Check CloudWatch alarms
        console.print("[bold]3. Checking CloudWatch alarms...[/bold]")
        alarms = self._check_alarms(cluster, service)
        report["active_alarms"] = alarms

        # 4. Check task failures
        console.print("[bold]4. Checking task failures...[/bold]")
        failures = self._check_task_failures(cluster, service, hours)
        report["task_failures"] = failures

        # 5. Check metrics (CPU, Memory)
        console.print("[bold]5. Checking resource metrics...[/bold]")
        metrics = self._check_metrics(cluster, service, hours)
        report["metrics"] = metrics

        # 6. Generate timeline and root cause analysis
        console.print("\n[bold]6. Generating incident timeline...[/bold]\n")
        self._generate_timeline(report)
        self._identify_root_cause(report)

        return report

    def _check_service_status(self, cluster: str, service: str) -> dict:
        """Check current service status."""
        try:
            response = self.ecs_client.describe_services(
                cluster=cluster, services=[service]
            )

            if not response.get("services"):
                return {"status": "NOT_FOUND"}

            svc = response["services"][0]
            status = {
                "status": svc["status"],
                "desired_count": svc["desiredCount"],
                "running_count": svc["runningCount"],
                "pending_count": svc["pendingCount"],
                "active_deployments": len(svc.get("deployments", [])),
            }

            if status["running_count"] < status["desired_count"]:
                finding = (
                    f"Service degraded: {status['running_count']}/{status['desired_count']} "
                    f"tasks running"
                )
                console.print(f"  [red]! {finding}[/red]")
            else:
                console.print(
                    f"  [green]✓ Service running normally "
                    f"({status['running_count']}/{status['desired_count']})[/green]"
                )

            return status
        except Exception as e:
            console.print(f"  [red]Error checking service: {e}[/red]")
            return {"status": "ERROR", "error": str(e)}

    def _check_recent_deployments(
        self, cluster: str, service: str, hours: int
    ) -> list[dict]:
        """Check for recent deployments that might have caused issues."""
        try:
            response = self.ecs_client.describe_services(
                cluster=cluster, services=[service]
            )

            if not response.get("services"):
                return []

            svc = response["services"][0]
            deployments = svc.get("deployments", [])
            cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

            recent = []
            for dep in deployments:
                if dep["createdAt"] >= cutoff:
                    recent.append(
                        {
                            "id": dep["id"],
                            "status": dep["status"],
                            "task_definition": dep["taskDefinition"].split("/")[-1],
                            "rollout_state": dep.get("rolloutState", "N/A"),
                            "created_at": dep["createdAt"],
                        }
                    )

            if recent:
                console.print(
                    f"  [yellow]! Found {len(recent)} deployment(s) in the time window[/yellow]"
                )
                for dep in recent:
                    console.print(
                        f"    - {dep['task_definition']} ({dep['rollout_state']}) "
                        f"at {dep['created_at'].strftime('%H:%M:%S')}"
                    )
            else:
                console.print("  [green]✓ No recent deployments[/green]")

            return recent
        except Exception as e:
            console.print(f"  [red]Error: {e}[/red]")
            return []

    def _check_alarms(self, cluster: str, service: str) -> list[dict]:
        """Check for active CloudWatch alarms related to the service."""
        try:
            # Search for alarms with the service name
            response = self.cloudwatch_client.describe_alarms(
                StateValue="ALARM", MaxRecords=50
            )

            active_alarms = []
            for alarm in response.get("MetricAlarms", []):
                alarm_name = alarm["AlarmName"].lower()
                if (
                    service.lower() in alarm_name
                    or cluster.lower() in alarm_name
                    or "ecs" in alarm_name
                ):
                    active_alarms.append(
                        {
                            "name": alarm["AlarmName"],
                            "metric": alarm["MetricName"],
                            "namespace": alarm["Namespace"],
                            "state": alarm["StateValue"],
                            "reason": alarm.get("StateReason", ""),
                            "updated_at": alarm.get("StateUpdatedTimestamp"),
                        }
                    )

            if active_alarms:
                console.print(
                    f"  [red]! {len(active_alarms)} alarm(s) in ALARM state[/red]"
                )
                for alarm in active_alarms:
                    console.print(f"    - {alarm['name']} ({alarm['metric']})")
            else:
                console.print("  [green]✓ No active alarms[/green]")

            return active_alarms
        except Exception as e:
            console.print(f"  [red]Error checking alarms: {e}[/red]")
            return []

    def _check_task_failures(
        self, cluster: str, service: str, hours: int
    ) -> dict:
        """Check for recent task failures."""
        try:
            kwargs = {
                "cluster": cluster,
                "serviceName": service,
                "desiredStatus": "STOPPED",
            }

            task_arns = []
            paginator = self.ecs_client.get_paginator("list_tasks")
            for page in paginator.paginate(**kwargs):
                task_arns.extend(page.get("taskArns", []))

            if not task_arns:
                console.print("  [green]✓ No stopped tasks[/green]")
                return {"count": 0, "reasons": {}}

            # Get task details
            tasks = []
            for i in range(0, len(task_arns), 100):
                batch = task_arns[i : i + 100]
                response = self.ecs_client.describe_tasks(cluster=cluster, tasks=batch)
                tasks.extend(response.get("tasks", []))

            # Filter by time and count reasons
            cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
            reasons = {}
            recent_failures = 0

            for task in tasks:
                stopped_at = task.get("stoppedAt")
                if stopped_at and stopped_at >= cutoff:
                    recent_failures += 1
                    reason = task.get("stoppedReason", "Unknown")
                    reasons[reason] = reasons.get(reason, 0) + 1

            if recent_failures > 0:
                console.print(
                    f"  [red]! {recent_failures} task failure(s) in the time window[/red]"
                )
                for reason, count in sorted(reasons.items(), key=lambda x: x[1], reverse=True):
                    console.print(f"    - {reason} (x{count})")
            else:
                console.print("  [green]✓ No recent task failures[/green]")

            return {"count": recent_failures, "reasons": reasons}
        except Exception as e:
            console.print(f"  [red]Error: {e}[/red]")
            return {"count": 0, "reasons": {}, "error": str(e)}

    def _check_metrics(self, cluster: str, service: str, hours: int) -> dict:
        """Check ECS service metrics for anomalies."""
        try:
            end_time = datetime.now(timezone.utc)
            start_time = end_time - timedelta(hours=hours)

            metrics_result = {}

            # Check CPU utilization
            cpu_response = self.cloudwatch_client.get_metric_statistics(
                Namespace="AWS/ECS",
                MetricName="CPUUtilization",
                Dimensions=[
                    {"Name": "ClusterName", "Value": cluster},
                    {"Name": "ServiceName", "Value": service},
                ],
                StartTime=start_time,
                EndTime=end_time,
                Period=300,
                Statistics=["Average", "Maximum"],
            )

            cpu_data = cpu_response.get("Datapoints", [])
            if cpu_data:
                max_cpu = max(dp["Maximum"] for dp in cpu_data)
                avg_cpu = sum(dp["Average"] for dp in cpu_data) / len(cpu_data)
                metrics_result["cpu"] = {"max": max_cpu, "avg": avg_cpu}

                if max_cpu > 90:
                    console.print(
                        f"  [red]! CPU peaked at {max_cpu:.1f}% (avg: {avg_cpu:.1f}%)[/red]"
                    )
                elif max_cpu > 70:
                    console.print(
                        f"  [yellow]! CPU peaked at {max_cpu:.1f}% (avg: {avg_cpu:.1f}%)[/yellow]"
                    )
                else:
                    console.print(
                        f"  [green]✓ CPU normal - max {max_cpu:.1f}%, avg {avg_cpu:.1f}%[/green]"
                    )

            # Check Memory utilization
            mem_response = self.cloudwatch_client.get_metric_statistics(
                Namespace="AWS/ECS",
                MetricName="MemoryUtilization",
                Dimensions=[
                    {"Name": "ClusterName", "Value": cluster},
                    {"Name": "ServiceName", "Value": service},
                ],
                StartTime=start_time,
                EndTime=end_time,
                Period=300,
                Statistics=["Average", "Maximum"],
            )

            mem_data = mem_response.get("Datapoints", [])
            if mem_data:
                max_mem = max(dp["Maximum"] for dp in mem_data)
                avg_mem = sum(dp["Average"] for dp in mem_data) / len(mem_data)
                metrics_result["memory"] = {"max": max_mem, "avg": avg_mem}

                if max_mem > 90:
                    console.print(
                        f"  [red]! Memory peaked at {max_mem:.1f}% (avg: {avg_mem:.1f}%)[/red]"
                    )
                elif max_mem > 70:
                    console.print(
                        f"  [yellow]! Memory peaked at {max_mem:.1f}% (avg: {avg_mem:.1f}%)[/yellow]"
                    )
                else:
                    console.print(
                        f"  [green]✓ Memory normal - max {max_mem:.1f}%, avg {avg_mem:.1f}%[/green]"
                    )

            if not cpu_data and not mem_data:
                console.print("  [dim]No metric data available[/dim]")

            return metrics_result
        except Exception as e:
            console.print(f"  [red]Error fetching metrics: {e}[/red]")
            return {}

    def _generate_timeline(self, report: dict):
        """Generate a timeline of events from the incident data."""
        timeline = []

        # Add deployment events
        for dep in report.get("recent_deployments", []):
            timeline.append(
                {
                    "time": dep["created_at"],
                    "type": "DEPLOYMENT",
                    "message": f"Deployment {dep['task_definition']} ({dep['rollout_state']})",
                }
            )

        # Add alarm events
        for alarm in report.get("active_alarms", []):
            if alarm.get("updated_at"):
                timeline.append(
                    {
                        "time": alarm["updated_at"],
                        "type": "ALARM",
                        "message": f"Alarm triggered: {alarm['name']}",
                    }
                )

        # Sort by time
        timeline.sort(key=lambda x: x["time"])
        report["timeline"] = timeline

        if timeline:
            tree = Tree("[bold]Incident Timeline[/bold]")
            for event in timeline:
                time_str = event["time"].strftime("%H:%M:%S")
                type_colors = {
                    "DEPLOYMENT": "cyan",
                    "ALARM": "red",
                    "FAILURE": "red",
                    "METRIC": "yellow",
                }
                color = type_colors.get(event["type"], "white")
                tree.add(f"[dim]{time_str}[/dim] [{color}][{event['type']}][/{color}] {event['message']}")

            console.print(tree)

    def _identify_root_cause(self, report: dict):
        """Attempt to identify the root cause from correlated data."""
        candidates = []

        # Check if deployment preceded failures
        deployments = report.get("recent_deployments", [])
        failures = report.get("task_failures", {})

        if deployments and failures.get("count", 0) > 0:
            candidates.append(
                {
                    "cause": "Recent deployment may have introduced a bug",
                    "confidence": "HIGH",
                    "evidence": f"Deployment of {deployments[0]['task_definition']} "
                    f"followed by {failures['count']} task failures",
                    "remediation": [
                        "Roll back to previous task definition",
                        "Check application logs for the new version",
                        "Compare old and new task definitions for changes",
                    ],
                }
            )

        # Check resource exhaustion
        metrics = report.get("metrics", {})
        if metrics.get("memory", {}).get("max", 0) > 85:
            candidates.append(
                {
                    "cause": "Memory exhaustion",
                    "confidence": "HIGH" if metrics["memory"]["max"] > 95 else "MEDIUM",
                    "evidence": f"Memory peaked at {metrics['memory']['max']:.1f}%",
                    "remediation": [
                        "Increase task memory allocation",
                        "Profile the application for memory leaks",
                        "Scale out (add more tasks) to distribute load",
                    ],
                }
            )

        if metrics.get("cpu", {}).get("max", 0) > 85:
            candidates.append(
                {
                    "cause": "CPU exhaustion",
                    "confidence": "HIGH" if metrics["cpu"]["max"] > 95 else "MEDIUM",
                    "evidence": f"CPU peaked at {metrics['cpu']['max']:.1f}%",
                    "remediation": [
                        "Increase task CPU allocation",
                        "Optimize application performance",
                        "Scale out (add more tasks) to distribute load",
                    ],
                }
            )

        # Check for specific failure patterns
        if failures.get("reasons"):
            for reason, count in failures["reasons"].items():
                if "CannotPull" in reason:
                    candidates.append(
                        {
                            "cause": "Container image pull failure",
                            "confidence": "HIGH",
                            "evidence": f"{count} tasks failed with: {reason}",
                            "remediation": [
                                "Verify image exists in the registry",
                                "Check ECR permissions and VPC connectivity",
                                "Ensure the task execution role has ECR access",
                            ],
                        }
                    )
                elif "OutOfMemory" in reason:
                    candidates.append(
                        {
                            "cause": "Out of Memory (OOM Kill)",
                            "confidence": "HIGH",
                            "evidence": f"{count} tasks OOM killed",
                            "remediation": [
                                "Increase container memory limits",
                                "Add memory-based auto-scaling",
                                "Profile application memory usage",
                            ],
                        }
                    )

        report["root_cause_candidates"] = candidates

        # Print root cause analysis
        if candidates:
            console.print(f"\n[bold red]Root Cause Analysis[/bold red]\n")
            for i, candidate in enumerate(candidates, 1):
                confidence_color = {
                    "HIGH": "red",
                    "MEDIUM": "yellow",
                    "LOW": "cyan",
                }.get(candidate["confidence"], "white")

                console.print(
                    Panel(
                        f"[bold]Probable Cause:[/bold] {candidate['cause']}\n"
                        f"[bold]Confidence:[/bold] [{confidence_color}]{candidate['confidence']}[/{confidence_color}]\n"
                        f"[bold]Evidence:[/bold] {candidate['evidence']}\n\n"
                        f"[bold green]Remediation Steps:[/bold green]\n"
                        + "\n".join(
                            f"  {j}. {step}"
                            for j, step in enumerate(candidate["remediation"], 1)
                        ),
                        title=f"Candidate #{i}",
                        border_style=confidence_color,
                    )
                )
        else:
            console.print(
                Panel(
                    "[yellow]Could not determine a specific root cause from available data.\n"
                    "Consider checking:\n"
                    "  1. Application-level logs for errors\n"
                    "  2. Network connectivity (VPC, security groups)\n"
                    "  3. External dependency health (databases, APIs)\n"
                    "  4. Recent infrastructure changes[/yellow]",
                    title="Root Cause Inconclusive",
                    border_style="yellow",
                )
            )
