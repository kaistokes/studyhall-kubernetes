# Build from the repo root:
#   docker build -f web/Dockerfile --build-arg APP_VERSION=v1 -t studyhall-web .
# nginx-unprivileged is the official nginx image set up to run as a non-root user.
FROM nginxinc/nginx-unprivileged:1.27-alpine

# The version shown in the UI badge. Building with APP_VERSION=v2 gives the
# rollout demo a visible change.
ARG APP_VERSION=v1

COPY web/nginx.conf /etc/nginx/conf.d/default.conf
COPY web/static/ /usr/share/nginx/html/

# Writing into the html folder needs root for this one step, then back to nginx's user.
USER root
RUN printf "window.STUDYHALL_VERSION = '%s';\n" "$APP_VERSION" > /usr/share/nginx/html/version.js
USER 101

EXPOSE 8080
