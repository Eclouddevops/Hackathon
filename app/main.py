"""ECS SRE Assistant - CLI entry point."""

import click
from rich.console import Console
from rich.panel import Panel

from .config import config

console = Console()


BANNER = """
╔═══════════════════════════════════════════════════════════════╗
║           ECS SRE Assistant v1.0.0                            ║
║  Investigate task failures, analyze logs, troubleshoot deploys║
╚═══════════════════════════════════════════════════════════════╝
"""


@click.group()
@click.option("--region", default=None, help="AWS region override")
@click.option("--profile", default=None, help="AWS profile override")
@click.option("--verbose", is_flag=True, help="Enable verbose output")
def cli(region, profile, verbose):
    """ECS SRE Assistant - AI-powered ECS troubleshooting tool."""
    if region:
        config.aws_region = region
    if profile:
        config.aws_profile = profile
    if verbose:
        config.log_level = "DEBUG"


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", default=None, help="ECS service name (optional)")
@click.option("--hours", default=24, help="Hours to look back (default: 24)")
def investigate(cluster, service, hours):
    """Investigate ECS task failures in a cluster.

    Analyzes stopped tasks, identifies failure patterns, and provides
    actionable remediation steps.
    """
    from .ecs_investigator import ECSInvestigator

    console.print(BANNER)
    investigator = ECSInvestigator()
    investigator.investigate_cluster(cluster, service, hours)


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", required=True, help="ECS service name")
@click.option("--hours", default=2, help="Hours of logs to analyze (default: 2)")
@click.option("--log-group", default=None, help="CloudWatch log group (auto-detected if not set)")
def logs(cluster, service, hours, log_group):
    """Analyze CloudWatch logs for a service.

    Pulls logs from CloudWatch, identifies errors, categorizes them,
    and provides a timeline of issues.
    """
    from .log_analyzer import LogAnalyzer

    console.print(BANNER)
    analyzer = LogAnalyzer()
    analyzer.analyze_logs(cluster, service, hours, log_group)


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", required=True, help="ECS service name")
@click.option("--lines", default=50, help="Number of log lines to display")
@click.option("--log-group", default=None, help="CloudWatch log group")
def tail(cluster, service, lines, log_group):
    """Tail recent logs for a service.

    Displays the most recent log entries from the service's containers.
    """
    from .log_analyzer import LogAnalyzer

    analyzer = LogAnalyzer()
    analyzer.tail_logs(cluster, service, lines, log_group)


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", required=True, help="ECS service name")
def deployment(cluster, service):
    """Check deployment status of a service.

    Shows active deployments, rollout state, and identifies potential
    deployment issues.
    """
    from .deployment_monitor import DeploymentMonitor

    console.print(BANNER)
    monitor = DeploymentMonitor()
    monitor.get_deployment_status(cluster, service)


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", required=True, help="ECS service name")
@click.option("--hours", default=2, help="Hours to correlate (default: 2)")
def incident(cluster, service, hours):
    """Run full incident correlation.

    Correlates service status, deployments, alarms, task failures,
    and metrics to identify the root cause of an incident.
    """
    from .incident_correlator import IncidentCorrelator

    console.print(BANNER)
    correlator = IncidentCorrelator()
    correlator.correlate_incident(cluster, service, hours)


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", required=True, help="ECS service name")
@click.confirmation_option(prompt="Are you sure you want to force a new deployment?")
def deploy(cluster, service):
    """Force a new deployment of a service.

    Triggers a rolling restart of all tasks in the service using
    the current task definition.
    """
    from .deployment_monitor import DeploymentMonitor

    monitor = DeploymentMonitor()
    monitor.force_new_deployment(cluster, service)


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", required=True, help="ECS service name")
def health(cluster, service):
    """Check the health status of an ECS service.

    Reports running/desired task counts, deployment status,
    and overall service health.
    """
    from .ecs_investigator import ECSInvestigator

    investigator = ECSInvestigator()
    investigator.check_service_health(cluster, service)


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
@click.option("--service", required=True, help="ECS service name")
@click.option("--limit", default=10, help="Number of events to show")
def events(cluster, service, limit):
    """Show recent service events.

    Displays recent ECS service events which include deployment
    progress, task state changes, and errors.
    """
    from .ecs_investigator import ECSInvestigator

    investigator = ECSInvestigator()
    investigator.get_service_events(cluster, service, limit)


@cli.command()
def list_clusters():
    """List all ECS clusters in the account."""
    from .ecs_investigator import ECSInvestigator

    investigator = ECSInvestigator()
    clusters = investigator.list_clusters()

    if clusters:
        console.print("\n[bold blue]ECS Clusters:[/bold blue]\n")
        for cluster_arn in clusters:
            name = cluster_arn.split("/")[-1]
            console.print(f"  [cyan]{name}[/cyan] ({cluster_arn})")
    else:
        console.print("[yellow]No ECS clusters found in the region.[/yellow]")


@cli.command()
@click.option("--cluster", required=True, help="ECS cluster name or ARN")
def list_services(cluster):
    """List all services in an ECS cluster."""
    from .ecs_investigator import ECSInvestigator

    investigator = ECSInvestigator()
    services = investigator.list_services(cluster)

    if services:
        console.print(f"\n[bold blue]Services in {cluster}:[/bold blue]\n")
        for service_arn in services:
            name = service_arn.split("/")[-1]
            console.print(f"  [cyan]{name}[/cyan]")
    else:
        console.print(f"[yellow]No services found in cluster '{cluster}'.[/yellow]")


if __name__ == "__main__":
    cli()
