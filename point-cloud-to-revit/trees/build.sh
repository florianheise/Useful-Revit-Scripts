#!/bin/sh
# Builds the tree finder into the extension. Needs the .NET 10 SDK, on any system.
set -e
cd "$(dirname "$0")"
dotnet build src -c Release --nologo -v quiet
mkdir -p ../PointCloudToRevit.extension/bin
cp src/bin/Release/net10.0-windows/PointCloudTrees.dll ../PointCloudToRevit.extension/bin/
