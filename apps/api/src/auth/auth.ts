import {
  type CanActivate,
  createParamDecorator,
  type ExecutionContext,
  Inject,
  Injectable,
  ServiceUnavailableException,
  SetMetadata,
  UnauthorizedException,
} from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import type { Request } from 'express';
import { ENV } from '../config/config.module.js';
import type { Env } from '../config/env.js';

/** The authenticated principal. Every space- and source-scoped query filters by `userId`. */
export type AuthUser = { readonly userId: string };

type AuthedRequest = Request & { user?: AuthUser };

const IS_PUBLIC = 'lp:isPublic';
/** Opt a route out of authentication (health checks). */
export const Public = () => SetMetadata(IS_PUBLIC, true);

/** Injects the authenticated user into a handler parameter. */
export const CurrentUser = createParamDecorator((_: unknown, ctx: ExecutionContext): AuthUser => {
  const user = ctx.switchToHttp().getRequest<AuthedRequest>().user;
  if (!user) throw new UnauthorizedException();
  return user;
});

/**
 * Auth seam until Phase 6 (ADR-026): every request acts as the seeded development user.
 * Controllers already take `@CurrentUser()` and services already filter by owner, so real
 * authentication replaces only this guard. It fails closed in production.
 */
@Injectable()
export class DevUserGuard implements CanActivate {
  constructor(
    private readonly reflector: Reflector,
    @Inject(ENV) private readonly env: Env,
  ) {}

  canActivate(ctx: ExecutionContext): boolean {
    const isPublic = this.reflector.getAllAndOverride<boolean>(IS_PUBLIC, [
      ctx.getHandler(),
      ctx.getClass(),
    ]);
    if (isPublic) return true;
    if (this.env.NODE_ENV === 'production') {
      throw new ServiceUnavailableException('authentication is not configured');
    }
    ctx.switchToHttp().getRequest<AuthedRequest>().user = { userId: this.env.DEV_USER_ID };
    return true;
  }
}
