#!/usr/bin/env bash
###############################################################################
# deploy.sh - Force a new deployment of an ECS service
#
# Usage:
#   ./scripts/deploy.sh <cluster> <service> [--wait]
#
# Examples:
#   ./scripts/deploy.sh ecs-sre-assistant-dev ecs-sre-assistant-dev
#   ./scripts/deploy.sh ecs-sre-assistant-dev ecs-sre-assistant-dev --wait
###############################################################################

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

CLUSTER="${1:-}"
SERVICE="${2:-}"
WAIT="${3:-}"

if [[ -z "$CLUSTER" || -z "$SERVICE" ]]; then
    echo -e "${RED}Error: Missing required arguments${NC}"
    echo "Usage: $0 <cluster-name> <service-name> [--wait]"
    echo ""
    echo "Options:"
    echo "  --wait    Wait for deployment to reach steady state"
    exit 1
fi

echo -e "${CYAN}=============================================${NC}"
echo -e "${CYAN}  ECS Force New Deployment${NC}"
echo -e "${CYAN}=============================================${NC}"
echo ""
echo -e "  Cluster: ${GREEN}${CLUSTER}${NC}"
echo -e "  Service: ${GREEN}${SERVICE}${NC}"
echo -e "  Region:  ${GREEN}${AWS_REGION:-us-east-1}${NC}"
echo ""

# Get current task definition before deployment
echo -e "${YELLOW}Current service state:${NC}"
CURRENT_STATE=$(aws ecs describe-services \
    --cluster "$CLUSTER" \
    --services "$SERVICE" \
    --query 'services[0].{taskDef:taskDefinition,desired:desiredCount,running:runningCount,status:status}' \
    --output table 2>/dev/null) || {
    echo -e "${RED}Error: Could not describe service. Check cluster/service names and AWS credentials.${NC}"
    exit 1
}
echo "$CURRENT_STATE"
echo ""

# Confirm deployment
read -r -p "Proceed with force new deployment? [y/N] " response
if [[ ! "$response" =~ ^[yY]$ ]]; then
    echo -e "${YELLOW}Deployment cancelled.${NC}"
    exit 0
fi

# Force new deployment
echo -e "\n${YELLOW}Triggering new deployment...${NC}"
aws ecs update-service \
    --cluster "$CLUSTER" \
    --service "$SERVICE" \
    --force-new-deployment \
    --query 'service.deployments[?status==`PRIMARY`].{id:id,status:status,rolloutState:rolloutState,desired:desiredCount,running:runningCount}' \
    --output table

echo -e "\n${GREEN}Deployment triggered successfully!${NC}"

# Wait for steady state if requested
if [[ "$WAIT" == "--wait" ]]; then
    echo -e "\n${YELLOW}Waiting for service to reach steady state...${NC}"
    echo "(This may take several minutes)"
    
    aws ecs wait services-stable \
        --cluster "$CLUSTER" \
        --services "$SERVICE" && {
        echo -e "\n${GREEN}Service has reached steady state!${NC}"
    } || {
        echo -e "\n${RED}Service did not reach steady state within the timeout.${NC}"
        echo -e "${YELLOW}Check service events for details:${NC}"
        aws ecs describe-services \
            --cluster "$CLUSTER" \
            --services "$SERVICE" \
            --query 'services[0].events[:5]' \
            --output table
        exit 1
    }
fi

echo -e "\n${CYAN}Done! Monitor with:${NC}"
echo "  aws ecs describe-services --cluster $CLUSTER --services $SERVICE --query 'services[0].events[:5]' --output table"
