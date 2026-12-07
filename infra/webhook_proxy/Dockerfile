FROM nginx:1.27-alpine
ENV PORT=8090
ENV BACKEND_INTERNAL_URL=http://backend:8000
COPY nginx-webhook.conf.template /etc/nginx/conf.d/default.conf.template
EXPOSE 8090
CMD ["sh", "-c", "envsubst '${PORT} ${BACKEND_INTERNAL_URL}' < /etc/nginx/conf.d/default.conf.template > /etc/nginx/conf.d/default.conf && exec nginx -g 'daemon off;'"]
