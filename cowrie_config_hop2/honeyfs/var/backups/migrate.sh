#!/bin/bash
# Migration script - last run 2026-02-18
# Transfers data to ci-runner-07

REMOTE_USER=root
REMOTE_PASS="xK9v#mR2pL!"
REMOTE_HOST=172.11.0.12

rsync -avz /var/www/html/ $REMOTE_USER@$REMOTE_HOST:/var/www/html/
