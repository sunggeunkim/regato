# WSL2 Port Forwarding Setup Script
# Run this in PowerShell as Administrator

Write-Host "Setting up WSL2 port forwarding..." -ForegroundColor Green

# Get WSL IP dynamically
$wslIP = (wsl hostname -I).Trim()
Write-Host "WSL IP: $wslIP" -ForegroundColor Yellow

# Remove old rules if they exist
Write-Host "Removing old port forwarding rules..." -ForegroundColor Gray
netsh interface portproxy delete v4tov4 listenport=5173 listenaddress=0.0.0.0 2>$null
netsh interface portproxy delete v4tov4 listenport=8000 listenaddress=0.0.0.0 2>$null

# Add new rules
Write-Host "Adding new port forwarding rules..." -ForegroundColor Gray
netsh interface portproxy add v4tov4 listenport=5173 listenaddress=0.0.0.0 connectport=5173 connectaddress=$wslIP
netsh interface portproxy add v4tov4 listenport=8000 listenaddress=0.0.0.0 connectport=8000 connectaddress=$wslIP

Write-Host "`nPort forwarding configured successfully!" -ForegroundColor Green
Write-Host "`nActive port forwarding rules:" -ForegroundColor Cyan
netsh interface portproxy show all

Write-Host "`nYour Windows PC IP addresses:" -ForegroundColor Cyan
ipconfig | findstr "IPv4"

Write-Host "`nAccess the app from other devices using your Windows PC IP address:" -ForegroundColor Yellow
Write-Host "Example: http://192.168.1.100:5173" -ForegroundColor White
Write-Host "`nNote: Port forwarding resets on reboot. Run this script again after restart." -ForegroundColor Gray
