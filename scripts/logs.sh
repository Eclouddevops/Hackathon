#!/usr/bin/env bash
###############################################################################
# logs.sh - Tail or search ECS container logs from CloudWatch
#
# Usage:
#   ./scripts/logs.sh <log-group> [options]
#
# Options:
#   --tail          Follow logs in real-time (default: last 100 lines)
#   --hours N       Show logs from last N hours (default: 1)
#   --filter TERM   Filter logs by term
#   --errors        Show only error-level logs
#
# Examples:
#   ./scripts/logs.sh /ecs/ecs-sre-assistant-dev
#   ./scripts/logs.sh /ecs/ecs-sre-assistant-dev --tail
#   ./scripts/logs.sh /ecs/ecs-sre-assistant-dev --errors --hours 4
#   ./scripts/logs.sh /ecs/ecs-sre-assistant-dev --filter "OutOfMemory"
###############################################################################

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

LOG_GROUP="${1:-}"
shift || true

# Parse options
TAIL=false
HOURS=1
FILTER=""
ERRORS_ONLY=false

while [[ $# -gt 0 ]]; do
    case $1 in
        --tail)
            TAIL=true
            shift
            ;;
        --hours)
            HOURS="${2:-1}"
            shift 2
            ;;
        --filter)
            FILTER="${2:-}"
            shift 2
            ;;
        --errors)
            ERRORS_ONLY=true
            shift
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            exit 1
            ;;
    esac
done

if [[ -z "$LOG_GROUP" ]]; then
    echo -e "${RED}Error: Log group name required${NC}"
    echo "Usage: $0 <log-group> [--tail] [--hours N] [--filter TERM] [--errors]"
    echo ""
    echo "Available log groups:"
    aws logs describe-log-groups --query 'logGroups[].logGroupName' --output table 2>/dev/null
    exit 1
fi

echo -e "${CYAN}=============================================${NC}"
echo -e "${CYAN}  CloudWatch Log Viewer${NC}"
echo -e "${CYAN}=============================================${NC}"
echo ""
echo -e "  Log Group:  ${GREEN}${LOG_GROUP}${NC}"
echo -e "  Time Range: ${GREEN}Last ${HOURS} hour(s)${NC}"
[[ -n "$FILTER" ]] && echo -e "  Filter:     ${GREEN}${FILTER}${NC}"
[[ "$ERRORS_ONLY" == "true" ]] && echo -e "  Mode:       ${YELLOW}Errors Only${NC}"
echo ""

# Calculate start time (epoch milliseconds)
START_TIME=$(date -d "${HOURS} hours ago" +%s000 2>/dev/null || date -v-${HOURS}H +%s000 2>/dev/null)

# Build filter pattern
FILTER_PATTERN=""
if [[ "$ERRORS_ONLY" == "true" ]]; then
    FILTER_PATTERN='?"ERROR" ?"Exception" ?"FATAL" ?"CRITICAL" ?"Traceback"'
elif [[ -n "$FILTER" ]]; then
    FILTER_PATTERN="\"${FILTER}\""
fi

if [[ "$TAIL" == "true" ]]; then
    # Live tail mode
    echo -e "${YELLOW}Live tailing logs (Ctrl+C to stop)...${NC}\n"
    
    if [[ -n "$FILTER_PATTERN" ]]; then
        aws logs tail "$LOG_GROUP" \
            --follow \
            --since "${HOURS}h" \
            --filter-pattern "$FILTER_PATTERN" \
            --format short 2>/dev/null || {
            echo -e "${RED}Error: aws logs tail requires AWS CLI v2${NC}"
            exit 1
        }
    else
        aws logs tail "$LOG_GROUP" \
            --follow \
            --since "${HOURS}h" \
            --format short 2>/dev/null || {
            echo -e "${RED}Error: aws logs tail requires AWS CLI v2${NC}"
            exit 1
        }
    fi
else
    # Static log fetch
    echo -e "${YELLOW}Fetching logs...${NC}\n"
    
    FILTER_CMD="aws logs filter-log-events --log-group-name $LOG_GROUP --start-time $START_TIME --interleaved"
    [[ -n "$FILTER_PATTERN" ]] && FILTER_CMD="$FILTER_CMD --filter-pattern '$FILTER_PATTERN'"
    
    eval $FILTER_CMD \
        --query 'events[].{timestamp:timestamp,message:message}' \
        --output text 2>/dev/null | \
    while IFS=$'\t' read -r timestamp message; do
        # Convert epoch ms to readable format
        if [[ -n "$timestamp" ]]; then
            READABLE_TIME=$(date -d "@$((timestamp/1000))" '+%H:%M:%S' 2>/dev/null || echo "$timestamp")
            
            # Color code based on content
            if echo "$message" | grep -qiE 'error|exception|fatal|critical'; then
                echo -e "  ${DIM:-}${READABLE_TIME}${NC} ${RED}${message}${NC}"
            elif echo "$message" | grep -qiE 'warn'; then
                echo -e "  ${DIM:-}${READABLE_TIME}${NC} ${YELLOW}${message}${NC}"
            else
                echo -e "  ${DIM:-}${READABLE_TIME}${NC} ${message}"
            fi
        fi
    done | head -200
    
    echo ""
    echo -e "${CYAN}Showing up to 200 log entries. Use --tail for live streaming.${NC}"
fi
