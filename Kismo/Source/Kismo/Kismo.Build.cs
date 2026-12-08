using UnrealBuildTool;

public class Kismo : ModuleRules
{
	public Kismo(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine" });
		PrivateDependencyModuleNames.AddRange(new string[]
		{
			"UnrealEd", "BlueprintGraph", "Kismet", "KismetCompiler", "UMG", "UMGEditor", "Slate", "SlateCore", "RenderCore", "ImageCore", "GraphEditor", "RHI", "AssetRegistry", "Json", "MaterialEditor", "EditorFramework"
		});
	}
}
