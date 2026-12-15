from sqlalchemy import Column, ForeignKey, Integer, text


def tenant_column(*, index=True):
    return Column(Integer, ForeignKey('tenants.id'), nullable=False, index=index,
                  server_default=text('coalesce(request_tenant(),1)'))
