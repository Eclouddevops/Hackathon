# ECS SRE Assistant

An AI-powered SRE (Site Reliability Engineering) assistant that investigates Amazon ECS task failures, analyzes CloudWatch logs, and troubleshoots deployments automatically.

## Features

- **ECS Task Failure Investigation** - Automatically detect and analyze stopped ECS tasks, identify failure reasons, and provide actionable remediation steps
- **CloudWatch Log Analysis** - Pull and parse logs from ECS containers to identify errors, exceptions, and anomalies
- **Deployment Troubleshooting** - Monitor deployments, detect rollback events, and diagnose deployment failures
- **Incident Correlation** - Correlate alerts, metrics, and recent deployments during an outage
- **Self-Service Operations** - Restart services, force new deployments, and check service health

## Architecture

```
+-------------------+     +-------------------+     +-------------------+
|   CLI / Web UI    | --> |  SRE Assistant    | --> |   AWS APIs        |
|   (User Input)    |     |  (Python App)     |     |   (ECS, CW, EC2) |
+-------------------+     +-------------------+     +-------------------+
                                    |
                                    v
                          +-------------------+
                          |  AI Analysis      |
                          |  Engine           |
                          +-------------------+
```

## Project Structure

```
.
├── app/                        # Main application code
│   ├── __init__.py
│   ├── main.py                 # CLI entry point
│   ├── ecs_investigator.py     # ECS task failure investigation
│   ├── log_analyzer.py         # CloudWatch log analysis
│   ├── deployment_monitor.py   # Deployment troubleshooting
│   ├── incident_correlator.py  # Incident response correlation
│   └── config.py               # Configuration management
├── infrastructure/             # Terraform IaC (reference for existing infra)
│   ├── main.tf                 # Main Terraform config
│   ├── variables.tf            # Input variables
│   ├── outputs.tf              # Output values
│   ├── vpc.tf                  # VPC networking
│   ├── ecs.tf                  # ECS cluster and services
│   ├── iam.tf                  # IAM roles and policies
│   ├── cloudwatch.tf           # CloudWatch log groups and alarms
│   ├── alb.tf                  # Application Load Balancer
│   └── terraform.tfvars.example
├── scripts/                    # Helper shell scripts
│   ├── deploy.sh               # Force new deployment
│   ├── investigate.sh          # Quick task failure check
│   ├── logs.sh                 # Tail container logs
│   ├── health-check.sh         # Service health check
│   └── rollback.sh             # Service rollback
├── .github/
│   └── workflows/
│       └── ci-cd.yml           # GitHub Actions pipeline
├── Dockerfile                  # Container image
├── docker-compose.yml          # Local development
├── requirements.txt            # Python dependencies
├── pyproject.toml              # Project metadata
└── README.md                   # This file
```

## Quick Start

### Prerequisites

- Python 3.11+
- AWS CLI configured with appropriate credentials
- Docker (optional, for containerized deployment)
- Terraform 1.5+ (for infrastructure provisioning)

### Installation

```bash
# Clone the repository
git clone https://github.com/Eclouddevops/Hackathon.git
cd Hackathon

# Create virtual environment
python -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configure AWS credentials
export AWS_REGION=us-east-1
export AWS_PROFILE=your-profile
```

### Usage

```bash
# Investigate recent task failures in a cluster
python -m app.main investigate --cluster my-cluster

# Analyze logs for a specific service
python -m app.main logs --cluster my-cluster --service my-service --hours 2

# Check deployment status
python -m app.main deployment --cluster my-cluster --service my-service

# Run full incident correlation
python -m app.main incident --cluster my-cluster --service my-service

# Force a new deployment
python -m app.main deploy --cluster my-cluster --service my-service

# Health check
python -m app.main health --cluster my-cluster --service my-service
```

### Docker Usage

```bash
# Build the image
docker build -t ecs-sre-assistant .

# Run with AWS credentials
docker run -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_REGION \
  ecs-sre-assistant investigate --cluster my-cluster
```

## Infrastructure Reference

The `infrastructure/` directory contains Terraform configurations that **document the existing AWS infrastructure**. These files serve as Infrastructure-as-Code references for the ECS environment being managed by this tool. They are not intended to provision new infrastructure, but rather to:

- Document the current architecture (VPC, ECS, ALB, CloudWatch)
- Provide a baseline for understanding IAM permissions required
- Reference alarm thresholds and scaling configurations
- Help onboard new team members to the existing setup

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `AWS_REGION` | AWS region | `us-east-1` |
| `AWS_PROFILE` | AWS CLI profile | `default` |
| `ECS_CLUSTER` | Default ECS cluster name | - |
| `LOG_LEVEL` | Logging verbosity | `INFO` |
| `MAX_LOG_HOURS` | Max hours of logs to fetch | `24` |

## Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Hackathon

Built for the [Archestra.AI Hackathon](https://archestra.ai) (July 22-29) - turning a weekly DevOps workflow into a real AI-powered application.
