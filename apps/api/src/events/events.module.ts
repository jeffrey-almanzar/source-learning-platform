import { Module } from '@nestjs/common';
import { SourcesModule } from '../sources/sources.module.js';
import { SpacesModule } from '../spaces/spaces.module.js';
import { EventsController } from './events.controller.js';
import { EventsService } from './events.service.js';

@Module({
  imports: [SourcesModule, SpacesModule],
  controllers: [EventsController],
  providers: [EventsService],
})
export class EventsModule {}
