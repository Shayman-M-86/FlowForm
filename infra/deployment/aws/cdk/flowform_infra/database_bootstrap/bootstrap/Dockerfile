FROM public.ecr.aws/lambda/python:3.13

COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir --requirement ${LAMBDA_TASK_ROOT}/requirements.txt

COPY . ${LAMBDA_TASK_ROOT}/bootstrap
COPY --from=database_init *.sql ${LAMBDA_TASK_ROOT}/bootstrap/sql/
COPY --from=schema core.sql response.sql ${LAMBDA_TASK_ROOT}/bootstrap/schema/

CMD ["bootstrap.handler.handler"]
