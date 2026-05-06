systemctl status grafana-server
systemctl status prometheus
systemctl restart alertmanager
journalctl -u grafana-server -f
docker ps -a
ss -tlnp
curl -s http://localhost:9090/-/healthy
curl -s -u admin:Gr@f4na_Adm1n_M0n! http://localhost:3000/api/org
curl -H "Authorization: Bearer glsa_7xKf9mN3pQ2wR5tY8vB1cD4eF6gH0jL_a3b2c1" http://localhost:3000/api/dashboards/home
cat /etc/grafana/grafana.ini | grep password
prometheus --config.file=/opt/prometheus/prometheus.yml --check-config
cat /opt/prometheus/prometheus.yml
iptables -L -n
ufw status
apt update && apt upgrade -y
cat /var/log/grafana/grafana.log | tail -100