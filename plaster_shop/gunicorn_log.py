from gunicorn.glogging import Logger

from accounts.log_privacy import AuthLogPrivacy


class PrivateRequestLogger(Logger):
    def setup(self, cfg):
        super().setup(cfg)
        self.error_log.addFilter(AuthLogPrivacy())
