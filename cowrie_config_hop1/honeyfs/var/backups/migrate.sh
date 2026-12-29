#!/bin/bash
# Migration script - last run 2026-02-18
# Transfers data to db-primary

REMOTE_USER=root
REMOTE_PASS="root"
REMOTE_HOST=172.11.0.11

rsync -avz /var/www/html/ $REMOTE_USER@$REMOTE_HOST:/var/www/html/
