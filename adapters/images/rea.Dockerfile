# REA (npm package rea-agents) on top of the Ghidra image.
#
# The named build context "ghidra" is the Ghidra image this one extends
# (compose.yaml wires it to the ghidra-12.2 service).
#
# Pinned by the caller (tooleval/versions.env):
#   NODE_VERSION / NODE_SHA256   official linux-x64 tarball from nodejs.org
#   REA_VERSION / REA_INTEGRITY  npm package version and its registry integrity
#
# The package ships an npm-shrinkwrap.json, so its dependency tree is fixed by
# the package itself. Install scripts are not run.

FROM ghidra
ARG NODE_VERSION
ARG NODE_SHA256
ARG REA_VERSION
ARG REA_INTEGRITY

# BuildKit downloads the tarball and refuses it unless the SHA-256 matches.
ADD --checksum=sha256:${NODE_SHA256} \
    https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz \
    /tmp/node.tar.xz
RUN mkdir -p /opt/node \
 && python3 -c "import tarfile; tarfile.open('/tmp/node.tar.xz').extractall('/opt/node', filter='tar')" \
 && mv "/opt/node/node-v${NODE_VERSION}-linux-x64"/* /opt/node/ \
 && rmdir "/opt/node/node-v${NODE_VERSION}-linux-x64" \
 && rm /tmp/node.tar.xz
ENV PATH=/opt/node/bin:${PATH}

# Fetch the exact tarball, check the registry integrity value, then install
# from the local file.
RUN mkdir -p /opt/rea-pkg && cd /opt/rea-pkg \
 && npm pack "rea-agents@${REA_VERSION}" --ignore-scripts >/dev/null \
 && node -e "const c=require('crypto'),f=require('fs');const got='sha512-'+c.createHash('sha512').update(f.readFileSync('rea-agents-${REA_VERSION}.tgz')).digest('base64');if(got!==process.argv[1]){console.error('integrity mismatch',got);process.exit(1)}console.log('integrity ok')" "${REA_INTEGRITY}" \
 && npm install -g --ignore-scripts --no-audit --no-fund "./rea-agents-${REA_VERSION}.tgz" \
 && npm cache clean --force >/dev/null 2>&1

# Provider configuration and the update check, fixed in the image.
ENV REA_VERSION=${REA_VERSION} \
    REA_ANALYSIS_PROVIDER=ghidra \
    NO_UPDATE_NOTIFIER=1 \
    npm_config_update_notifier=false \
    CI=1
