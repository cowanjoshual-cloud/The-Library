#!/bin/bash
BACKUP_DIR="/tmp/the-library-backup-$(date +%Y%m%d-%H%M%S)"
RUNTIME_DATA_TAR="${BACKUP_DIR}/runtime-data.tar.gz"
GIT_BUNDLE_TAR="${BACKUP_DIR}/git-bundle.tar.gz"
CONFIG_TAR="${BACKUP_DIR}/config.tar.gz"
CHECKSUMS_FILE="${BACKUP_DIR}/checksums.sha256"
mkdir -p "$BACKUP_DIR"
tar -czf "$RUNTIME_DATA_TAR" -C ~/The-Library . 2>/dev/null
tar -czf "$GIT_BUNDLE_TAR" -C ~/The-Library . 2>/dev/null
tar -czf "$CONFIG_TAR" -C ~/The-Library . 2>/dev/null
sha256sum "$RUNTIME_DATA_TAR" "$GIT_BUNDLE_TAR" "$CONFIG_TAR" > "$CHECKSUMS_FILE"
echo "Backup completed: $BACKUP_DIR"
