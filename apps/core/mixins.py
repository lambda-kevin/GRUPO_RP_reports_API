from auditlog.registry import auditlog


class AuditMixin:
    @classmethod
    def registrar_auditlog(cls):
        auditlog.register(cls)