"""Package configuration for the AYON MCP server addon."""
# Required: lower case addon name e.g. 'deadline', otherwise addon
#   will be invalid
name = "mcp"

# Optional: Addon title shown in UI, 'name' is used by default e.g. 'Deadline'
title = "AYON MCP server"

# Required: Valid semantic version (https://semver.org/)
version = "0.4.0"

# Name of client code directory imported in AYON launcher
# - do not specify if there is no client code
client_dir = None

services_version = version

# NOTE: AYON ignores anything here except "image" - environment
#   for a service is set on the service itself (Services page,
#   or the service API's "config.env"). Under ASH the service
#   defaults to tunnel mode on its own (AYON_MCP_TRANSPORT).
#   This is fixed by https://github.com/ynput/ayon-backend/pull/1162

# You can enable OTEL (OpenTelemetry) for the service by configuring 
# the environment variables below.
# "OTEL_METRIC_EXPORT_INTERVAL": "5000",
# "OTEL_EXPORTER_OTLP_ENDPOINT": "http://ayon-vector:4317",
# "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
# "OTEL_EXPORTER_OTLP_INSECURE": "true",
# "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://ayon-tempo:4317"
# (modify endpoint URLs as needed)

services = {
    "mcp": {
        "image": f"ynput/ayon-mcp:{services_version}",
        
        "environment": {
            "AYON_MCP_TRANSPORT": "tunnel"
        }
    },
}

# Version compatibility with AYON server
# 1.17.8 takes ``x-as-application`` from service users (ayon-backend#1298).
ayon_server_version = ">=1.17.8,<2.0.0"
# Version compatibility with AYON launcher
# ayon_launcher_version = ">=1.0.2"

# Mapping of addon name to version requirements
# - addon with specified version range must exist to be able to use this addon
ayon_required_addons = {}
# Mapping of addon name to version requirements
# - if addon is used in the same bundle, the version range must be valid
ayon_compatible_addons = {}
