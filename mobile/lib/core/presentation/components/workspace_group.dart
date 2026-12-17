import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/theme/app_spacing.dart';

typedef WorkspaceLink = ({String label, IconData icon, String path});

WorkspaceLink workspaceLink(String label, IconData icon, String path) =>
    (label: label, icon: icon, path: path);

class WorkspaceGroup extends StatelessWidget {
  const WorkspaceGroup({super.key, required this.title, required this.links});

  final String title;
  final List<WorkspaceLink> links;

  @override
  Widget build(BuildContext context) {
    if (links.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: AppSpacing.md),
      child: Card(
        margin: EdgeInsets.zero,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(
                AppSpacing.md,
                AppSpacing.md,
                AppSpacing.md,
                AppSpacing.xs,
              ),
              child: Semantics(
                header: true,
                child: LocalizedText(
                  title,
                  style: Theme.of(context).textTheme.titleMedium,
                ),
              ),
            ),
            for (final link in links)
              ListTile(
                leading: Icon(link.icon),
                title: LocalizedText(link.label),
                trailing: const Icon(Icons.chevron_right),
                onTap: () {
                  if (link.path.startsWith('/development')) {
                    context.go(link.path);
                  } else {
                    context.push(link.path);
                  }
                },
              ),
          ],
        ),
      ),
    );
  }
}
