#!/bin/bash
set -e

##
# Orchestrate must-execute object generation for all Magma targets.
# This script builds the Docker image and runs gen_ll_dot_magma.sh
# for each target in parallel using tmux.
#
# Usage: ./run_must_execute_magma.sh [target1 target2 ...]
# Example: ./run_must_execute_magma.sh libxml2 openssl sqlite3
#
# If no targets specified, defaults to all three supported targets.
##

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

# Default targets if none specified
if [ $# -eq 0 ]; then
    TARGETS=("libxml2" "openssl" "sqlite3")
else
    TARGETS=("$@")
fi

IMAGE_NAME="magma/must_execute_gen:latest"
SESSION_NAME="must-execute-magma"

echo "============================================"
echo "Must-Execute Object Generation for Magma"
echo "============================================"
echo "Repository root: $REPO_ROOT"
echo "Targets: ${TARGETS[*]}"
echo ""

# -------------------------------------------------------------------
# Step 1: Build Docker image
# -------------------------------------------------------------------
echo "Building Docker image: $IMAGE_NAME ..."
docker build -t "$IMAGE_NAME" \
    -f "$SCRIPT_DIR/Dockerfile.must_execute_gen" \
    "$REPO_ROOT"

echo "Docker image built successfully."
echo ""

# -------------------------------------------------------------------
# Step 2: Run generation for each target
# -------------------------------------------------------------------

# Check if running in interactive mode (tmux available and multiple targets)
if [ ${#TARGETS[@]} -gt 1 ] && command -v tmux &>/dev/null; then
    # Parallel mode with tmux
    if tmux has-session -t "$SESSION_NAME" 2>/dev/null; then
        echo "Error: tmux session '$SESSION_NAME' already exists."
        echo "Kill it with: tmux kill-session -t $SESSION_NAME"
        exit 1
    fi

    echo "Creating tmux session: $SESSION_NAME"
    tmux new-session -d -s "$SESSION_NAME" -n "${TARGETS[0]}"

    CPU_START=0

    for i in "${!TARGETS[@]}"; do
        TARGET="${TARGETS[$i]}"
        CONTAINER_NAME="must-exec-magma-${TARGET}"

        # Calculate CPU set (4 CPUs per target for faster builds)
        CPU1=$((CPU_START + i * 4))
        CPU2=$((CPU_START + i * 4 + 3))
        CPUSET="${CPU1}-${CPU2}"

        echo "Setting up: $TARGET (CPUs: $CPUSET)"

        if [ $i -gt 0 ]; then
            tmux new-window -t "$SESSION_NAME:$i" -n "$TARGET"
        fi

        # Build the command to run in tmux
        CMD="docker rm -f $CONTAINER_NAME 2>/dev/null || true; \
             docker run --name $CONTAINER_NAME \
                 --cpuset-cpus=\"$CPUSET\" \
                 --memory=16g \
                 $IMAGE_NAME \
                 bash /gen_ll_dot_magma.sh $TARGET && \
             echo 'Copying results...' && \
             docker cp $CONTAINER_NAME:/magma/targets/$TARGET/data/must_execute-compact.pkl \
                 $REPO_ROOT/targets/$TARGET/data/must_execute-compact.pkl && \
             echo 'Results copied to $REPO_ROOT/targets/$TARGET/data/' && \
             docker rm -f $CONTAINER_NAME && \
             echo '=== COMPLETED: $TARGET ==='"

        tmux send-keys -t "$SESSION_NAME:$i" "$CMD" C-m
    done

    echo ""
    echo "============================================"
    echo "Tmux session '$SESSION_NAME' created"
    echo "============================================"
    echo ""
    for i in "${!TARGETS[@]}"; do
        TARGET="${TARGETS[$i]}"
        CPU1=$((CPU_START + i * 4))
        CPU2=$((CPU_START + i * 4 + 3))
        echo "  Window $i: $TARGET (CPUs: ${CPU1}-${CPU2})"
    done
    echo ""
    echo "Attach: tmux attach -t $SESSION_NAME"
    echo "Kill:   tmux kill-session -t $SESSION_NAME"

else
    # Sequential mode (single target or no tmux)
    for TARGET in "${TARGETS[@]}"; do
        echo "=== Processing: $TARGET ==="
        CONTAINER_NAME="must-exec-magma-${TARGET}"

        # Ensure data directory exists on host
        mkdir -p "$REPO_ROOT/targets/$TARGET/data"

        # Remove old container if exists
        docker rm -f "$CONTAINER_NAME" 2>/dev/null || true

        # Run generation (64 CPUs for parallel dot generation)
        docker run --name "$CONTAINER_NAME" \
            --cpuset-cpus="${CPUSET:-0-63}" \
            --memory=16g \
            "$IMAGE_NAME" \
            bash /gen_ll_dot_magma.sh "$TARGET"

        # Copy results back to host
        echo "Copying results..."
        docker cp "$CONTAINER_NAME:/magma/targets/$TARGET/data/must_execute-compact.pkl" \
            "$REPO_ROOT/targets/$TARGET/data/must_execute-compact.pkl"

        echo "Results copied to $REPO_ROOT/targets/$TARGET/data/"
        ls -lh "$REPO_ROOT/targets/$TARGET/data/must_execute-compact.pkl"

        # Cleanup container
        docker rm -f "$CONTAINER_NAME"
        echo "=== COMPLETED: $TARGET ==="
        echo ""
    done

    echo "============================================"
    echo "All targets completed!"
    echo "============================================"
    echo ""
    for TARGET in "${TARGETS[@]}"; do
        PKL="$REPO_ROOT/targets/$TARGET/data/must_execute-compact.pkl"
        if [ -f "$PKL" ]; then
            echo "  $TARGET: $(ls -lh "$PKL" | awk '{print $5}')"
        else
            echo "  $TARGET: MISSING"
        fi
    done
fi
