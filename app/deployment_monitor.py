"""Deployment Monitor - Track and troubleshoot ECS deployments."""

import boto3
from datetime import datetime, timezone
from typing import Optional
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn

from .config import config

console = Console()


class DeploymentMonitor:
    """Monitors ECS deployments and helps troubleshoot deployment failures."""

    def __init__(self):
        session = boto3.Session(**config.get_boto_session_kwargs())
        self.ecs_client = session.client("ecs")
        self.codedeploy_client = session.client("codedeploy")

    def get_deployment_status(self, cluster: str, service: str) -> dict:
        """Get the current deployment status of a service."""
        response = self.ecs_client.describe_services(
            cluster=cluster, services=[service]
        )

        if not response.get("services"):
            console.print(f"[red]Service '{service}' not found in cluster '{cluster}'[/red]")
            return {}

        svc = response["services"][0]
        deployments = svc.get("deployments", [])

        console.print(f"\n[bold blue]Deployment Status: {service}[/bold blue]\n")

        result = {
            "service": service,
            "cluster": cluster,
            "deployment_controller": svc.get("deploymentController", {}).get("type", "ECS"),
            "deployments": [],
            "rollout_state": None,
        }

        table = Table(title="Active Deployments", show_lines=True)
        table.add_column("ID", style="cyan", width=10)
        table.add_column("Status", width=12)
        table.add_column("Task Def", style="dim", width=25)
        table.add_column("Desired", justify="right", width=8)
        table.add_column("Running", justify="right", width=8)
        table.add_column("Pending", justify="right", width=8)
        table.add_column("Rollout", width=15)
        table.add_column("Created", style="dim", width=18)

        for dep in deployments:
            dep_id = dep["id"][:8]
            status = dep["status"]
            task_def = dep["taskDefinition"].split("/")[-1]
            desired = str(dep["desiredCount"])
            running = str(dep["runningCount"])
            pending = str(dep["pendingCount"])
            rollout_state = dep.get("rolloutState", "N/A")
            created = dep["createdAt"].strftime("%m-%d %H:%M:%S")

            # Color code status
            if status == "PRIMARY":
                status_display = f"[green]{status}[/green]"
            elif status == "ACTIVE":
                status_display = f"[yellow]{status}[/yellow]"
            else:
                status_display = f"[red]{status}[/red]"

            # Color code rollout state
            if rollout_state == "COMPLETED":
                rollout_display = f"[green]{rollout_state}[/green]"
            elif rollout_state == "IN_PROGRESS":
                rollout_display = f"[yellow]{rollout_state}[/yellow]"
            elif rollout_state == "FAILED":
                rollout_display = f"[red]{rollout_state}[/red]"
            else:
                rollout_display = rollout_state

            table.add_row(
                dep_id, status_display, task_def, desired, running, pending, rollout_display, created
            )

            result["deployments"].append(
                {
                    "id": dep["id"],
                    "status": status,
                    "task_definition": task_def,
                    "desired": dep["desiredCount"],
                    "running": dep["runningCount"],
                    "pending": dep["pendingCount"],
                    "rollout_state": rollout_state,
                    "rollout_reason": dep.get("rolloutStateReason", ""),
                    "created_at": dep["createdAt"],
                }
            )

            if status == "PRIMARY":
                result["rollout_state"] = rollout_state

        console.print(table)

        # Deployment analysis
        self._analyze_deployment(result)

        return result

    def _analyze_deployment(self, result: dict):
        """Analyze deployment state and provide guidance."""
        deployments = result["deployments"]
        issues = []

        # Check for stuck deployments
        for dep in deployments:
            if dep["status"] == "PRIMARY" and dep["rollout_state"] == "IN_PROGRESS":
                if dep["running"] == 0 and dep["desired"] > 0:
                    issues.append(
                        "PRIMARY deployment has 0 running tasks - new tasks may be failing to start"
                    )
                elif dep["running"] < dep["desired"]:
                    issues.append(
                        f"PRIMARY deployment is at {dep['running']}/{dep['desired']} tasks - "
                        "deployment may be stalled"
                    )

            if dep["status"] == "ACTIVE":
                issues.append(
                    "Previous deployment still ACTIVE - rolling update in progress or stuck"
                )

            if dep["rollout_state"] == "FAILED":
                issues.append(
                    f"Deployment FAILED: {dep.get('rollout_reason', 'Unknown reason')}"
                )

        if len(deployments) > 2:
            issues.append(
                f"Multiple deployments active ({len(deployments)}) - possible cascading deployments"
            )

        if issues:
            console.print(f"\n[bold yellow]Deployment Issues Detected:[/bold yellow]")
            for i, issue in enumerate(issues, 1):
                console.print(f"  [yellow]{i}.[/yellow] {issue}")

            console.print(f"\n[bold green]Recommended Actions:[/bold green]")
            console.print("  1. Check recent service events for error messages")
            console.print("  2. Investigate stopped tasks for failure reasons")
            console.print("  3. Verify the new task definition can start successfully")
            console.print("  4. Check target group health if behind a load balancer")
            console.print("  5. Consider rolling back if the deployment is stuck")
        else:
            console.print(
                Panel(
                    "[green]Deployment looks healthy - all tasks running at desired count.[/green]",
                    title="Deployment OK",
                    border_style="green",
                )
            )

    def force_new_deployment(self, cluster: str, service: str) -> dict:
        """Force a new deployment of the service (restarts all tasks)."""
        console.print(f"\n[bold blue]Forcing New Deployment[/bold blue]")
        console.print(f"  Cluster: [cyan]{cluster}[/cyan]")
        console.print(f"  Service: [cyan]{service}[/cyan]\n")

        try:
            response = self.ecs_client.update_service(
                cluster=cluster, service=service, forceNewDeployment=True
            )

            svc = response["service"]
            console.print(
                Panel(
                    f"[green]New deployment initiated successfully![/green]\n\n"
                    f"[bold]Service:[/bold] {svc['serviceName']}\n"
                    f"[bold]Task Definition:[/bold] {svc['taskDefinition'].split('/')[-1]}\n"
                    f"[bold]Desired Count:[/bold] {svc['desiredCount']}\n\n"
                    f"[dim]Tasks will be replaced in a rolling fashion based on "
                    f"deployment configuration.[/dim]",
                    title="Deployment Triggered",
                    border_style="green",
                )
            )

            return {
                "success": True,
                "service": svc["serviceName"],
                "task_definition": svc["taskDefinition"],
            }

        except Exception as e:
            console.print(f"[red]Failed to force deployment: {e}[/red]")
            return {"success": False, "error": str(e)}

    def get_deployment_history(self, cluster: str, service: str) -> list[dict]:
        """Get deployment history from service events."""
        response = self.ecs_client.describe_services(
            cluster=cluster, services=[service]
        )

        if not response.get("services"):
            return []

        svc = response["services"][0]
        events = svc.get("events", [])

        # Filter deployment-related events
        deployment_events = []
        deployment_keywords = [
            "deployment",
            "registered",
            "deregistered",
            "steady state",
            "has begun draining",
            "was stopped",
            "started",
            "rolling",
        ]

        for event in events:
            message = event["message"].lower()
            if any(kw in message for kw in deployment_keywords):
                deployment_events.append(
                    {
                        "timestamp": event["createdAt"],
                        "message": event["message"],
                    }
                )

        console.print(f"\n[bold blue]Deployment History: {service}[/bold blue]\n")

        for event in deployment_events[:20]:
            ts = event["timestamp"].strftime("%Y-%m-%d %H:%M:%S")
            msg = event["message"]

            if "steady state" in msg.lower():
                style = "green"
            elif "stopped" in msg.lower() or "failed" in msg.lower():
                style = "red"
            else:
                style = "yellow"

            console.print(f"  [dim]{ts}[/dim] [{style}]{msg}[/{style}]")

        return deployment_events

    def compare_task_definitions(self, old_td: str, new_td: str) -> dict:
        """Compare two task definitions to identify changes."""
        old_response = self.ecs_client.describe_task_definition(taskDefinition=old_td)
        new_response = self.ecs_client.describe_task_definition(taskDefinition=new_td)

        old_def = old_response["taskDefinition"]
        new_def = new_response["taskDefinition"]

        changes = []

        # Compare CPU/Memory
        if old_def.get("cpu") != new_def.get("cpu"):
            changes.append(f"CPU: {old_def.get('cpu')} -> {new_def.get('cpu')}")
        if old_def.get("memory") != new_def.get("memory"):
            changes.append(f"Memory: {old_def.get('memory')} -> {new_def.get('memory')}")

        # Compare container definitions
        old_containers = {c["name"]: c for c in old_def.get("containerDefinitions", [])}
        new_containers = {c["name"]: c for c in new_def.get("containerDefinitions", [])}

        for name in set(list(old_containers.keys()) + list(new_containers.keys())):
            if name not in old_containers:
                changes.append(f"Container ADDED: {name}")
            elif name not in new_containers:
                changes.append(f"Container REMOVED: {name}")
            else:
                old_c = old_containers[name]
                new_c = new_containers[name]
                if old_c.get("image") != new_c.get("image"):
                    changes.append(
                        f"Container '{name}' image: {old_c.get('image')} -> {new_c.get('image')}"
                    )
                if old_c.get("cpu") != new_c.get("cpu"):
                    changes.append(
                        f"Container '{name}' cpu: {old_c.get('cpu')} -> {new_c.get('cpu')}"
                    )
                if old_c.get("memory") != new_c.get("memory"):
                    changes.append(
                        f"Container '{name}' memory: {old_c.get('memory')} -> {new_c.get('memory')}"
                    )

        console.print(f"\n[bold blue]Task Definition Changes[/bold blue]")
        console.print(f"  Old: [dim]{old_td}[/dim]")
        console.print(f"  New: [dim]{new_td}[/dim]\n")

        if changes:
            for change in changes:
                console.print(f"  [yellow]~[/yellow] {change}")
        else:
            console.print("  [green]No significant changes detected[/green]")

        return {"old": old_td, "new": new_td, "changes": changes}
